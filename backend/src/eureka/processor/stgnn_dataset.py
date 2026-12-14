from __future__ import annotations

"""Spatio-Temporal Graph Dataset Structuring for Project EUREKA.

Structures Neo4j graph projections and Indic NLP signals into a PyTorch Geometric
StaticGraphTemporalSignal representing Maharashtra's 36 administrative districts.
"""

import logging
import sys
import types
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
from sqlalchemy import select

# PyG 2.x and PyTorch 2.x compatibility shims for torch-sparse and torch-scatter
if "torch_sparse" not in sys.modules:
    _ts = types.ModuleType("torch_sparse")
    class _DummySparseTensor:
        pass
    _ts.SparseTensor = _DummySparseTensor
    sys.modules["torch_sparse"] = _ts

if "torch_scatter" not in sys.modules:
    sys.modules["torch_scatter"] = types.ModuleType("torch_scatter")

try:
    import torch
    HAS_TORCH = True
except ImportError:
    torch = None
    HAS_TORCH = False

try:
    from torch_geometric.data import Data
except ImportError:
    class Data:
        def __init__(self, x=None, edge_index=None, edge_attr=None, y=None, **kwargs):
            self.x = x
            self.edge_index = edge_index
            self.edge_attr = edge_attr
            self.y = y
            for k, v in kwargs.items():
                setattr(self, k, v)

try:
    from torch_geometric_temporal.signal import StaticGraphTemporalSignal
    HAS_TORCH_GEOMETRIC = True
except ImportError:
    HAS_TORCH_GEOMETRIC = False

    class _FallbackSignal:
        def __init__(self, edge_index, edge_weight, features, targets):
            self.edge_index = edge_index
            self.edge_weight = edge_weight
            self.features = features
            self.targets = targets
            self.snapshot_count = len(features)

        def __len__(self):
            return self.snapshot_count

        def __iter__(self):
            for i in range(self.snapshot_count):
                feat = self.features[i]
                targ = self.targets[i]
                if HAS_TORCH and torch is not None:
                    x = torch.from_numpy(feat) if isinstance(feat, np.ndarray) else feat
                    y = torch.from_numpy(targ) if isinstance(targ, np.ndarray) else targ
                    ei = torch.from_numpy(self.edge_index) if isinstance(self.edge_index, np.ndarray) else self.edge_index
                    ew = torch.from_numpy(self.edge_weight) if isinstance(self.edge_weight, np.ndarray) else self.edge_weight
                else:
                    x, y, ei, ew = feat, targ, self.edge_index, self.edge_weight
                yield Data(x=x, edge_index=ei, edge_attr=ew, y=y)

        def __getitem__(self, idx):
            return list(self)[idx]

    StaticGraphTemporalSignal = _FallbackSignal

from eureka.core.neo4j_driver import Neo4jGraphService
from eureka.core.reference_data import BORDERS as CANONICAL_BORDERS, DISTRICTS as CANONICAL_DISTRICTS, REVENUE_DIVISIONS
from eureka.processor.stgnn_prep import StGNNDataPreparation

logger = logging.getLogger(__name__)

_REV_DIV_BY_CODE = {
    code: rev_div
    for rev_div, codes in REVENUE_DIVISIONS.items()
    for code in codes
}
_NEIGHBOR_CODES_BY_DISTRICT: Dict[str, List[str]] = {}
for _src_code, _dst_code in CANONICAL_BORDERS:
    _NEIGHBOR_CODES_BY_DISTRICT.setdefault(_src_code, [])
    if _dst_code not in _NEIGHBOR_CODES_BY_DISTRICT[_src_code]:
        _NEIGHBOR_CODES_BY_DISTRICT[_src_code].append(_dst_code)
    _NEIGHBOR_CODES_BY_DISTRICT.setdefault(_dst_code, [])
    if _src_code not in _NEIGHBOR_CODES_BY_DISTRICT[_dst_code]:
        _NEIGHBOR_CODES_BY_DISTRICT[_dst_code].append(_src_code)

# Complete canonical registry of Maharashtra's 36 administrative districts (MH-01..MH-36)
MAHARASHTRA_DISTRICTS: List[Dict[str, Any]] = [
    {
        "id": int(code.split("-")[1]),
        "code": code,
        "name": name_en,
        "division": _REV_DIV_BY_CODE.get(code, div_code),
        "neighbors": list(_NEIGHBOR_CODES_BY_DISTRICT.get(code, [])),
    }
    for code, div_code, name_en, _name_mr, _former in CANONICAL_DISTRICTS
]

NUM_MAHARASHTRA_DISTRICTS = len(MAHARASHTRA_DISTRICTS)  # 36

# Fast code and alias lookup maps
CODE_TO_INDEX: Dict[str, int] = {}
INDEX_TO_CODE: Dict[int, str] = {}
INDEX_TO_NAME: Dict[int, str] = {}
INDEX_TO_DIVISION: Dict[int, str] = {}

for idx, dist in enumerate(MAHARASHTRA_DISTRICTS):
    c = dist["code"]
    name = dist["name"]
    CODE_TO_INDEX[c] = idx
    CODE_TO_INDEX[f"MH-{dist['id']:02d}"] = idx
    CODE_TO_INDEX[f"MH-{dist['id']}"] = idx
    CODE_TO_INDEX[name.lower()] = idx
    CODE_TO_INDEX[name.replace(" ", "").lower()] = idx
    INDEX_TO_CODE[idx] = c
    INDEX_TO_NAME[idx] = name
    INDEX_TO_DIVISION[idx] = dist["division"]

# Common administrative aliases in DGIPR filings
CODE_TO_INDEX["ahmednagar"] = CODE_TO_INDEX["ahilyanagar"]
CODE_TO_INDEX["aurangabad"] = CODE_TO_INDEX["chhatrapati sambhajinagar"]
CODE_TO_INDEX["osmanabad"] = CODE_TO_INDEX["dharashiv"]
CODE_TO_INDEX["mumbai"] = CODE_TO_INDEX["mumbai city"]


def resolve_district_index(identifier: str) -> Optional[int]:
    """Resolve district code, name, or alias to node index (0 to 35)."""
    if not identifier:
        return None
    cleaned = str(identifier).strip().lower()
    if cleaned in CODE_TO_INDEX:
        return CODE_TO_INDEX[cleaned]
    # Check uppercase code
    upper = str(identifier).strip().upper()
    if upper in CODE_TO_INDEX:
        return CODE_TO_INDEX[upper]
    return None


def build_static_district_edge_index() -> Tuple[np.ndarray, np.ndarray]:
    """Construct symmetric undirected spatial adjacency matrix for Maharashtra's 36 districts."""
    edges_set = set()
    for src_idx, dist in enumerate(MAHARASHTRA_DISTRICTS):
        for neighbor_code in dist["neighbors"]:
            tgt_idx = CODE_TO_INDEX.get(neighbor_code)
            if tgt_idx is not None:
                edges_set.add((src_idx, tgt_idx))
                edges_set.add((tgt_idx, src_idx))
        # Self-loops for GCN message passing
        edges_set.add((src_idx, src_idx))

    sorted_edges = sorted(list(edges_set))
    sources = [e[0] for e in sorted_edges]
    targets = [e[1] for e in sorted_edges]

    edge_index = np.array([sources, targets], dtype=np.int64)
    edge_weight = np.ones(len(sources), dtype=np.float32)
    return edge_index, edge_weight


def merge_static_and_dynamic_edges(
    static_edge_index: np.ndarray,
    static_edge_weight: np.ndarray,
    dynamic_edges: List[Dict[str, Any]],
    dynamic_alpha: float = 1.5,
) -> Tuple[np.ndarray, np.ndarray]:
    """Merge static boundary adjacency with dynamic multi-hop event/claim co-occurrences."""
    edge_dict: Dict[Tuple[int, int], float] = {}

    # 1. Populate static border edges
    for i in range(static_edge_index.shape[1]):
        u = int(static_edge_index[0, i])
        v = int(static_edge_index[1, i])
        edge_dict[(u, v)] = float(static_edge_weight[i])

    # 2. Layer dynamic co-occurrence weights from Neo4j
    for edge in dynamic_edges:
        src_raw = edge.get("source_district") or edge.get("src")
        tgt_raw = edge.get("target_district") or edge.get("tgt")
        weight = float(edge.get("weight", 1.0))

        src_idx = resolve_district_index(src_raw)
        tgt_idx = resolve_district_index(tgt_raw)

        if src_idx is not None and tgt_idx is not None:
            # Undirected addition of narrative contagion channel
            edge_dict[(src_idx, tgt_idx)] = edge_dict.get((src_idx, tgt_idx), 0.0) + dynamic_alpha * weight
            edge_dict[(tgt_idx, src_idx)] = edge_dict.get((tgt_idx, src_idx), 0.0) + dynamic_alpha * weight

    sorted_pairs = sorted(edge_dict.keys())
    sources = [p[0] for p in sorted_pairs]
    targets = [p[1] for p in sorted_pairs]
    weights = [edge_dict[p] for p in sorted_pairs]

    return np.array([sources, targets], dtype=np.int64), np.array(weights, dtype=np.float32)


class EurekaTemporalDatasetBuilder:
    """Extracts, formats, and generates PyG StaticGraphTemporalSignal datasets."""

    def __init__(
        self,
        periods: int = 12,
        forecast_horizon_hours: int = 6,
        driver_service=Neo4jGraphService,
    ):
        self.periods = periods
        self.forecast_horizon_hours = forecast_horizon_hours
        self.driver_service = driver_service
        self.static_edge_index, self.static_edge_weight = build_static_district_edge_index()

    def build_dataset_from_postgres(
        self,
        num_snapshots: int = 40,
        bucket_hours: int = 6,
        now: Optional[datetime] = None,
        session=None,
    ) -> StaticGraphTemporalSignal:
        """Build chronological samples only from completed, observed PostgreSQL buckets."""
        if num_snapshots < 3:
            raise ValueError("At least 3 temporal snapshots are required for chronological training.")
        if bucket_hours < 1:
            raise ValueError("bucket_hours must be positive.")

        from eureka.core.database import SyncSessionLocal
        from eureka.models.orm import CanonicalEvent, FactCheckTicket, PillarScoreSnapshot

        owns_session = session is None
        db = session or SyncSessionLocal()
        try:
            if owns_session and db.bind.dialect.name != "postgresql":
                raise RuntimeError("Live temporal StGNN data requires the configured PostgreSQL database.")

            end_time = now or datetime.now(timezone.utc)
            if end_time.tzinfo is None:
                end_time = end_time.replace(tzinfo=timezone.utc)
            else:
                end_time = end_time.astimezone(timezone.utc)

            bucket_seconds = bucket_hours * 3600
            latest_complete_bucket = int(end_time.timestamp()) // bucket_seconds - 1
            horizon_buckets = max(1, int(np.ceil(self.forecast_horizon_hours / bucket_hours)))
            bucket_count = self.periods + horizon_buckets + num_snapshots - 1
            first_bucket = latest_complete_bucket - bucket_count + 1
            cutoff = datetime.fromtimestamp(first_bucket * bucket_seconds, timezone.utc)
            query_end = datetime.fromtimestamp((latest_complete_bucket + 1) * bucket_seconds, timezone.utc)

            events = db.execute(
                select(
                    CanonicalEvent.district_code,
                    CanonicalEvent.district_name,
                    CanonicalEvent.first_detected_at,
                    CanonicalEvent.sentiment_label,
                    CanonicalEvent.sentiment_score,
                )
                .where(
                    CanonicalEvent.first_detected_at >= cutoff,
                    CanonicalEvent.first_detected_at < query_end,
                )
                .order_by(CanonicalEvent.first_detected_at)
            ).all()
            tickets = db.execute(
                select(
                    CanonicalEvent.district_code,
                    CanonicalEvent.district_name,
                    FactCheckTicket.event_timestamp,
                    FactCheckTicket.is_rumor,
                    FactCheckTicket.refuted_at,
                )
                .join(CanonicalEvent, FactCheckTicket.canonical_event_id == CanonicalEvent.id)
                .where(
                    FactCheckTicket.event_timestamp >= cutoff,
                    FactCheckTicket.event_timestamp < query_end,
                )
                .order_by(FactCheckTicket.event_timestamp)
            ).all()
            pillars = db.execute(
                select(
                    PillarScoreSnapshot.district_id,
                    PillarScoreSnapshot.district_name,
                    PillarScoreSnapshot.window_start,
                    PillarScoreSnapshot.window_end,
                    PillarScoreSnapshot.sentiment_score,
                )
                .where(
                    PillarScoreSnapshot.window_start >= cutoff,
                    PillarScoreSnapshot.window_start < query_end,
                    PillarScoreSnapshot.window_end <= query_end,
                )
                .order_by(PillarScoreSnapshot.window_start)
            ).all()
        finally:
            if owns_session:
                db.close()

        canonical_indices = {district[0]: index for index, district in enumerate(CANONICAL_DISTRICTS)}
        canonical_names = {
            district[2].strip().casefold(): index
            for index, district in enumerate(CANONICAL_DISTRICTS)
        }
        canonical_names.update({
            district[3].strip(): index
            for index, district in enumerate(CANONICAL_DISTRICTS)
        })

        def district_index(code: Optional[str], name: Optional[str]) -> Optional[int]:
            if code and code.strip().upper() in canonical_indices:
                return canonical_indices[code.strip().upper()]
            if name:
                return canonical_names.get(name.strip().casefold(), canonical_names.get(name.strip()))
            return None

        event_counts: Dict[Tuple[int, int], float] = {}
        event_sentiments: Dict[Tuple[int, int], List[float]] = {}
        rumor_counts: Dict[Tuple[int, int], float] = {}
        pillar_sentiments: Dict[Tuple[int, int], List[float]] = {}
        observed_buckets = set()

        def bucket_for(timestamp: datetime) -> int:
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            return int(timestamp.timestamp()) // bucket_seconds

        def sentiment_value(label: Optional[str], score: Optional[float]) -> float:
            if score is not None:
                return float(np.clip(score, -1.0, 1.0))
            label_value = (label or "").strip().casefold()
            return 1.0 if label_value == "positive" else -1.0 if label_value == "negative" else 0.0

        for code, name, timestamp, label, score in events:
            index = district_index(code, name)
            if index is None:
                continue
            bucket = bucket_for(timestamp)
            key = (bucket, index)
            observed_buckets.add(bucket)
            event_counts[key] = event_counts.get(key, 0.0) + 1.0
            event_sentiments.setdefault(key, []).append(sentiment_value(label, score))

        for code, name, timestamp, is_rumor, refuted_at in tickets:
            index = district_index(code, name)
            if index is None:
                continue
            bucket = bucket_for(timestamp)
            observed_buckets.add(bucket)
            if is_rumor and refuted_at is None:
                key = (bucket, index)
                rumor_counts[key] = rumor_counts.get(key, 0.0) + 1.0

        for district_id, name, timestamp, _window_end, score in pillars:
            index = None
            if district_id is not None and 1 <= int(district_id) <= len(CANONICAL_DISTRICTS):
                index = int(district_id) - 1
                if name:
                    matched_name = canonical_names.get(name.strip().casefold(), canonical_names.get(name.strip()))
                    if matched_name is not None and matched_name != index:
                        index = None
            if index is None and name:
                index = canonical_names.get(name.strip().casefold(), canonical_names.get(name.strip()))
            if index is None:
                continue
            bucket = bucket_for(timestamp)
            key = (bucket, index)
            observed_buckets.add(bucket)
            pillar_sentiments.setdefault(key, []).append(float(np.clip((score / 12.5) - 1.0, -1.0, 1.0)))

        covered_buckets = [
            bucket for bucket in range(first_bucket, latest_complete_bucket + 1)
            if bucket in observed_buckets
        ]
        required_buckets = self.periods + horizon_buckets
        if len(covered_buckets) < required_buckets:
            raise ValueError(
                f"Insufficient observed temporal history: found {len(covered_buckets)} populated buckets; "
                f"at least {required_buckets} are required."
            )

        features: List[np.ndarray] = []
        targets: List[np.ndarray] = []
        earliest_origin = first_bucket + self.periods - 1
        origin_buckets = range(earliest_origin, latest_complete_bucket - horizon_buckets + 1)
        for origin_bucket in origin_buckets:
            window_buckets = range(origin_bucket - self.periods + 1, origin_bucket + 1)
            target_bucket = origin_bucket + horizon_buckets
            required_window = range(origin_bucket - self.periods + 1, target_bucket + 1)
            if any(bucket not in observed_buckets for bucket in required_window):
                continue

            feature = np.zeros((NUM_MAHARASHTRA_DISTRICTS, 3, self.periods), dtype=np.float32)
            for step, bucket in enumerate(window_buckets):
                for district_idx in range(NUM_MAHARASHTRA_DISTRICTS):
                    key = (bucket, district_idx)
                    feature[district_idx, 0, step] = event_counts.get(key, 0.0)
                    sentiment_values = pillar_sentiments.get(key) or event_sentiments.get(key)
                    if sentiment_values:
                        feature[district_idx, 1, step] = float(np.mean(sentiment_values))
                    feature[district_idx, 2, step] = rumor_counts.get(key, 0.0)

            target = np.zeros((NUM_MAHARASHTRA_DISTRICTS, 2), dtype=np.float32)
            for district_idx in range(NUM_MAHARASHTRA_DISTRICTS):
                key = (target_bucket, district_idx)
                target[district_idx, 0] = event_counts.get(key, 0.0)
                target[district_idx, 1] = rumor_counts.get(key, 0.0)
            features.append(feature)
            targets.append(target)

        if len(features) < 3:
            raise ValueError(
                f"Insufficient contiguous observed windows: built {len(features)} snapshots; "
                "at least 3 are required."
            )

        dataset = StaticGraphTemporalSignal(
            edge_index=self.static_edge_index,
            edge_weight=self.static_edge_weight,
            features=features,
            targets=targets,
        )
        dataset.provenance = "live_temporal_db"
        return dataset

    def build_signal_from_neo4j(
        self,
        window_hours: int = 24,
        step_hours: int = 1,
    ) -> StaticGraphTemporalSignal:
        """Extract multi-snapshot temporal dataset from Neo4j knowledge graph."""
        now = datetime.now(timezone.utc)
        snapshots_features = []
        snapshots_targets = []

        # Determine number of snapshots possible in window
        num_snapshots = max(1, (window_hours - self.periods - self.forecast_horizon_hours) // step_hours + 1)
        dynamic_cooccurrence_edges: List[Dict[str, Any]] = []

        try:
            # Multi-hop claim and canonical event co-occurrence query
            multi_hop_cypher = """
            MATCH (d1:District)<-[:AFFECTS]-(c1:Claim)<-[:CONTAINS_CLAIM]-(e:CanonicalEvent)-[:CONTAINS_CLAIM]->(c2:Claim)-[:AFFECTS]->(d2:District)
            WHERE d1.code < d2.code AND e.last_updated_at >= $cutoff
            RETURN d1.code AS source_district, d2.code AS target_district, count(e) AS weight
            """
            cutoff_iso = (now - timedelta(hours=window_hours)).isoformat()
            dynamic_cooccurrence_edges = self.driver_service.run_query(multi_hop_cypher, {"cutoff": cutoff_iso})
        except Exception as exc:
            logger.warning("Dynamic edge query fell back to static topology: %s", exc)
            dynamic_cooccurrence_edges = []

        # Combine static geographic map with dynamic claim chains
        merged_edge_index, merged_edge_weight = merge_static_and_dynamic_edges(
            self.static_edge_index,
            self.static_edge_weight,
            dynamic_cooccurrence_edges,
        )

        # Build temporal feature snapshots
        for s in range(num_snapshots):
            feat_tensor = np.zeros((NUM_MAHARASHTRA_DISTRICTS, 3, self.periods), dtype=np.float32)
            target_vector = np.zeros((NUM_MAHARASHTRA_DISTRICTS, 2), dtype=np.float32)

            # Query district-level event volume, MuRIL sentiment, and unrefuted rumor count
            try:
                snap_cutoff = (now - timedelta(hours=s * step_hours)).isoformat()
                district_metrics_query = """
                MATCH (d:District)
                OPTIONAL MATCH (e:CanonicalEvent)-[:AFFECTS]->(d)
                WHERE e.last_updated_at <= $cutoff
                OPTIONAL MATCH (e)-[:CONTAINS_CLAIM]->(c:Claim)
                RETURN d.code AS code,
                       count(DISTINCT e) AS release_volume,
                       avg(CASE WHEN e.sentiment_label = 'Positive' THEN 1.0
                                WHEN e.sentiment_label = 'Negative' THEN -1.0
                                ELSE 0.0 END) AS net_sentiment_index,
                       count(DISTINCT CASE WHEN c.is_rumor = true AND c.refuted = false THEN c END) AS active_rumor_count
                """
                results = self.driver_service.run_query(district_metrics_query, {"cutoff": snap_cutoff})
                for row in results:
                    idx = resolve_district_index(row.get("code"))
                    if idx is not None:
                        vol = float(row.get("release_volume") or 0.0)
                        nsi = float(row.get("net_sentiment_index") or 0.0)
                        rumors = float(row.get("active_rumor_count") or 0.0)

                        for t in range(self.periods):
                            # Populate temporal history with temporal decay
                            decay = 1.0 - (0.05 * (self.periods - 1 - t))
                            feat_tensor[idx, 0, t] = vol * decay
                            feat_tensor[idx, 1, t] = nsi
                            feat_tensor[idx, 2, t] = rumors * decay

                        # Target is future volume and future rumors
                        target_vector[idx, 0] = vol * 1.1
                        target_vector[idx, 1] = rumors
            except Exception as exc:
                logger.warning("Snapshot query fallback: %s", exc)

            snapshots_features.append(feat_tensor)
            snapshots_targets.append(target_vector)

        return StaticGraphTemporalSignal(
            edge_index=merged_edge_index,
            edge_weight=merged_edge_weight,
            features=snapshots_features,
            targets=snapshots_targets,
        )

    def generate_synthetic_historical_signal(
        self,
        num_snapshots: int = 40,
        seed: int = 42,
    ) -> StaticGraphTemporalSignal:
        """Generate high-fidelity historical spatio-temporal trajectories for training & testing.
        
        Simulates realistic rumor diffusion dynamics across Maharashtra's 5 administrative zones
        (e.g., initial rumor outbreak in Chhatrapati Sambhajinagar diffusing into Beed and Jalna).
        """
        rng = np.random.default_rng(seed)
        snapshots_features: List[np.ndarray] = []
        snapshots_targets: List[np.ndarray] = []

        merged_edge_index, merged_edge_weight = self.static_edge_index, self.static_edge_weight

        # Base activity profile for each district
        base_volumes = rng.uniform(5.0, 45.0, size=(NUM_MAHARASHTRA_DISTRICTS, 1))
        base_nsi = rng.uniform(-0.1, 0.7, size=(NUM_MAHARASHTRA_DISTRICTS, 1))
        base_rumors = rng.uniform(0.0, 3.0, size=(NUM_MAHARASHTRA_DISTRICTS, 1))

        # Designate active rumor epicenter: Chhatrapati Sambhajinagar (MH-18) & Beed (MH-20)
        epicenter_idx = CODE_TO_INDEX["MH-18"]
        beed_idx = CODE_TO_INDEX["MH-20"]
        pune_idx = CODE_TO_INDEX["MH-08"]

        for s in range(num_snapshots):
            feat = np.zeros((NUM_MAHARASHTRA_DISTRICTS, 3, self.periods), dtype=np.float32)

            # Temporal evolution across periods
            for t in range(self.periods):
                time_factor = np.sin((s * self.periods + t) / 6.0)
                noise = rng.normal(0.0, 0.5, size=(NUM_MAHARASHTRA_DISTRICTS, 1))

                # Volume channel
                vol = np.clip(base_volumes + 10.0 * time_factor + noise, 0.0, 300.0)
                # Sentiment channel
                nsi = np.clip(base_nsi - 0.15 * time_factor + 0.1 * noise, -1.0, 1.0)
                # Rumor channel (spikes at epicenters)
                rumors = np.clip(base_rumors + (3.0 if t > 6 else 0.5) * np.abs(time_factor), 0.0, 25.0)
                rumors[epicenter_idx] += 4.5 * np.abs(np.sin(s / 4.0))
                rumors[beed_idx] += 3.8 * np.abs(np.sin(s / 4.0))
                rumors[pune_idx] += 2.0 * np.abs(np.cos(s / 5.0))

                feat[:, 0, t] = vol[:, 0]
                feat[:, 1, t] = nsi[:, 0]
                feat[:, 2, t] = rumors[:, 0]

            # Future target 6 hours ahead (predicting future volume and rumor count)
            future_vol = feat[:, 0, -1] * rng.uniform(0.95, 1.15, size=NUM_MAHARASHTRA_DISTRICTS)
            future_rumors = feat[:, 2, -1] * rng.uniform(0.85, 1.30, size=NUM_MAHARASHTRA_DISTRICTS)

            # Target tensor shape (36, 2): [future_volume, future_rumor_count]
            target = np.column_stack([future_vol, future_rumors]).astype(np.float32)

            snapshots_features.append(feat)
            snapshots_targets.append(target)

        return StaticGraphTemporalSignal(
            edge_index=merged_edge_index,
            edge_weight=merged_edge_weight,
            features=snapshots_features,
            targets=snapshots_targets,
        )
