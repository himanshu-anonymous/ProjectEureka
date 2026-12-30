"""Celery application instance configuration for Project EUREKA."""

import os
from celery import Celery
from celery.schedules import crontab
from kombu import Exchange, Queue

from eureka.core.config import get_settings

settings = get_settings()

# Redis runs on 127.0.0.1 locally, or the docker service name 'redis' if running inside the network
REDIS_HOST = os.environ.get("REDIS_HOST", "127.0.0.1")
REDIS_PORT = os.environ.get("REDIS_PORT", "6379")
BROKER_URL = os.environ.get("CELERY_BROKER_URL", f"redis://{REDIS_HOST}:{REDIS_PORT}/0")
BACKEND_URL = os.environ.get("CELERY_RESULT_BACKEND", f"redis://{REDIS_HOST}:{REDIS_PORT}/1")

celery_app = Celery(
    "eureka_workers",
    broker=BROKER_URL,
    backend=BACKEND_URL,
    include=[
        "eureka.workers.ingestion_tasks",
        "eureka.workers.neo4j_tasks",
        "eureka.quad_ingestion.tasks",
        "eureka.irf_binding.binding_tasks",
        "eureka.processor.muril_tasks",
        "eureka.scoring.scoring_tasks",
        "eureka.conclusion.outbox_worker",
        "eureka.tasks.quad_tasks",
        "eureka.tasks.irf_tasks",
        "eureka.tasks.scoring_tasks",
        "eureka.tasks.outbox_tasks",
        "eureka.workers.extraction_tasks",
        "eureka.processor.onnx_runtime",
        "eureka.processor.onnx_reranker",
        "eureka.processor.multimodal_tasks",
        "eureka.processor.stgnn_trainer",
        "eureka.copilot.evidence_index",
        "eureka.copilot.question_sorter",
        "eureka.hermes.drafting_tasks",
        "eureka.ingestion.rss_connector",
        "eureka.ingestion.mahasamvad",
        "eureka.ingestion.fact_checks",
        "eureka.ingestion.whisper_stt",
        "eureka.alerts.rules_engine",
        "eureka.alerts.delivery",
        "eureka.departments.tasks",
        "eureka.briefs.tasks",
    ],
)

# Queues and exchanges configuration
default_exchange = Exchange("default", type="direct")
quad_exchange = Exchange("quad_ingestion", type="direct")
irf_exchange = Exchange("irf_binding", type="direct")
processor_exchange = Exchange("processor", type="direct")
ml_inference_exchange = Exchange("ml_inference", type="direct")
outbox_exchange = Exchange("outbox", type="direct")
stgnn_exchange = Exchange("stgnn", type="direct")
hermes_exchange = Exchange("hermes", type="direct")

celery_app.conf.task_queues = (
    Queue("default", default_exchange, routing_key="default"),
    Queue("quad_ingestion", quad_exchange, routing_key="quad_ingestion"),
    Queue("irf_binding", irf_exchange, routing_key="irf_binding"),
    Queue("processor", processor_exchange, routing_key="processor"),
    Queue("ml_inference", ml_inference_exchange, routing_key="ml_inference"),
    Queue("outbox", outbox_exchange, routing_key="outbox"),
    Queue("stgnn", stgnn_exchange, routing_key="stgnn"),
    Queue("hermes", hermes_exchange, routing_key="hermes"),
)

celery_app.conf.task_default_queue = "default"
celery_app.conf.task_default_exchange = "default"
celery_app.conf.task_default_routing_key = "default"

# Task routing
celery_app.conf.task_routes = {
    "eureka.workers.ingestion_tasks.*": {"queue": "default", "routing_key": "default"},
    "eureka.workers.neo4j_tasks.*": {"queue": "default", "routing_key": "default"},
    "eureka.quad_ingestion.tasks.*": {"queue": "quad_ingestion", "routing_key": "quad_ingestion"},
    "eureka.tasks.quad_tasks.*": {"queue": "quad_ingestion", "routing_key": "quad_ingestion"},
    "eureka.ingestion.rss_connector.*": {"queue": "quad_ingestion", "routing_key": "quad_ingestion"},
    "eureka.ingestion.mahasamvad.*": {"queue": "quad_ingestion", "routing_key": "quad_ingestion"},
    "eureka.ingestion.fact_checks.*": {"queue": "quad_ingestion", "routing_key": "quad_ingestion"},
    "eureka.ingestion.whisper_stt.*": {"queue": "ml_inference", "routing_key": "ml_inference"},
    "eureka.irf_binding.binding_tasks.*": {"queue": "irf_binding", "routing_key": "irf_binding"},
    "eureka.tasks.irf_tasks.*": {"queue": "irf_binding", "routing_key": "irf_binding"},
    "eureka.processor.muril_tasks.*": {"queue": "ml_inference", "routing_key": "ml_inference"},
    "eureka.processor.onnx_runtime.*": {"queue": "ml_inference", "routing_key": "ml_inference"},
    "eureka.processor.onnx_reranker.*": {"queue": "ml_inference", "routing_key": "ml_inference"},
    "eureka.processor.multimodal_tasks.*": {"queue": "ml_inference", "routing_key": "ml_inference"},
    "eureka.copilot.evidence_index.*": {"queue": "ml_inference", "routing_key": "ml_inference"},
    "eureka.copilot.question_sorter.*": {"queue": "ml_inference", "routing_key": "ml_inference"},
    "eureka.scoring.scoring_tasks.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.tasks.scoring_tasks.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.alerts.rules_engine.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.alerts.delivery.*": {"queue": "default", "routing_key": "default"},
    "eureka.departments.tasks.*": {"queue": "default", "routing_key": "default"},
    "eureka.briefs.tasks.*": {"queue": "default", "routing_key": "default"},
    "eureka.conclusion.outbox_worker.*": {"queue": "outbox", "routing_key": "outbox"},
    "eureka.tasks.outbox_tasks.*": {"queue": "outbox", "routing_key": "outbox"},
    "eureka.workers.extraction_tasks.*": {"queue": "processor", "routing_key": "processor"},
    "eureka.processor.stgnn_trainer.train_stgnn_task": {"queue": "stgnn", "routing_key": "stgnn"},
    "eureka.hermes.drafting_tasks.*": {"queue": "hermes", "routing_key": "hermes"},
}

# General worker settings
celery_app.conf.update(
    task_always_eager=settings.CELERY_TASK_ALWAYS_EAGER,
    task_eager_propagates=True,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,               # Idempotent task design - ack after processing
    task_reject_on_worker_lost=True,   # Re-queue on worker crash
    worker_prefetch_multiplier=4,      # Optimize for high-throughput chunk processing
    broker_connection_retry_on_startup=True,
)

# Periodic schedule (Celery Beat)
celery_app.conf.beat_schedule = {
    "poll-outbox-events-every-5s": {
        "task": "eureka.conclusion.outbox_worker.process_outbox_events_task",
        "schedule": float(settings.OUTBOX_POLL_INTERVAL_SECONDS),
        "options": {"queue": "outbox"},
    },
    "calculate-100-point-index-every-15m": {
        "task": "eureka.scoring.scoring_tasks.calculate_composite_index_task",
        "schedule": 900.0,  # 15 minutes
        "options": {"queue": "processor"},
    },
    "poll-multichannel-rss-feeds": {
        "task": "eureka.ingestion.rss_connector.poll_rss_feeds_task",
        "schedule": float(settings.RSS_POLL_INTERVAL_SECONDS),
        "options": {"queue": "quad_ingestion"},
    },
    "redispatch-unbound-raw-events": {
        "task": "eureka.irf_binding.binding_tasks.redispatch_unbound_events_task",
        "schedule": float(settings.RAW_EVENT_SWEEP_INTERVAL_SECONDS),
        "options": {"queue": "irf_binding", "expires": settings.RAW_EVENT_SWEEP_INTERVAL_SECONDS},
    },
    "refresh-evidence-index": {
        "task": "eureka.copilot.evidence_index.index_approved_evidence_task",
        "schedule": float(settings.EVIDENCE_INDEX_INTERVAL_SECONDS),
        "options": {"queue": "ml_inference", "expires": settings.EVIDENCE_INDEX_INTERVAL_SECONDS},
    },
    "evaluate-governance-alerts-every-5m": {
        "task": "eureka.alerts.rules_engine.evaluate_alert_rules_task",
        "schedule": 300.0,
        "options": {"queue": "processor"},
    },
}

if settings.MAHASAMVAD_POLL_INTERVAL_SECONDS:
    celery_app.conf.beat_schedule["import-new-official-releases"] = {
        "task": "eureka.ingestion.mahasamvad.poll_mahasamvad_task",
        "schedule": float(settings.MAHASAMVAD_POLL_INTERVAL_SECONDS),
        "options": {"queue": "quad_ingestion", "expires": settings.MAHASAMVAD_POLL_INTERVAL_SECONDS},
    }

if settings.FACT_CHECK_POLL_INTERVAL_SECONDS:
    celery_app.conf.beat_schedule["read-fact-check-feeds"] = {
        "task": "eureka.ingestion.fact_checks.poll_fact_checks_task",
        "schedule": float(settings.FACT_CHECK_POLL_INTERVAL_SECONDS),
        "options": {"queue": "quad_ingestion", "expires": settings.FACT_CHECK_POLL_INTERVAL_SECONDS},
    }

if settings.DEPARTMENT_TAGS_ENABLED:
    celery_app.conf.beat_schedule["tag-story-departments"] = {
        "task": "eureka.departments.tasks.tag_new_stories_task", "schedule": 300.0, "options": {"queue": "default", "expires": 300},
    }

if settings.ALERT_EMAIL_ENABLED:
    celery_app.conf.beat_schedule["email-new-alerts"] = {
        "task": "eureka.alerts.delivery.send_alert_emails_task", "schedule": 60.0, "options": {"queue": "default", "expires": 60},
    }

if settings.DEPARTMENT_BRIEFS_ENABLED:
    # 07:00 Indian time
    celery_app.conf.beat_schedule["draft-department-briefs"] = {
        "task": "eureka.briefs.tasks.draft_due_briefs_task", "schedule": crontab(hour=1, minute=30), "options": {"queue": "default", "expires": 3600},
    }
