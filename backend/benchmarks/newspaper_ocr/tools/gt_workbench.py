r"""Offline local HTTP workbench for Phase 4C.5 Marathi human transcription & review.

Runs completely locally on 127.0.0.1 with Python's standard library (zero cloud
services, zero external APIs/CDNs, and zero OCR engines or OCR-generated text).

Usage:
    & "$env:LOCALAPPDATA\eureka-ocr-bench\venv311\Scripts\python.exe" `
        backend/benchmarks/newspaper_ocr/tools/gt_workbench.py --open-browser
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional

# Ensure benchmark package imports work whether invoked via `python -m` or script path.
_BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(_BENCH_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(_BENCH_ROOT.parent))

from newspaper_ocr.evaluation.gt_workflow import (
    ALLOWED_VERIFICATION_STATUSES,
    EVAL_RULES,
    GroundTruthWorkflowStore,
    WorkflowNotFoundError,
    WorkflowValidationError,
    get_default_pilot_dir,
)
from newspaper_ocr.evaluation.normalization import normalize_for_evaluation, normalize_nfc


WORKBENCH_HTML = r"""<!DOCTYPE html>
<html lang="mr">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Project EUREKA — Phase 4C.5 Marathi Ground Truth Workbench</title>
<style>
  :root {
    --bg: #0f172a;
    --panel: #111827;
    --panel-alt: #1e293b;
    --border: #334155;
    --text: #f8fafc;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --accent-hover: #0ea5e9;
    --ok: #22c55e;
    --warn: #f59e0b;
    --err: #ef4444;
    --review: #a855f7;
    --draft: #3b82f6;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: "Segoe UI", "Nirmala UI", "Noto Sans Devanagari", system-ui, sans-serif;
    line-height: 1.45;
  }
  header {
    background: #020617;
    border-bottom: 1px solid var(--border);
    padding: 12px 18px;
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    align-items: center;
    justify-content: space-between;
  }
  .brand h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    letter-spacing: 0.2px;
  }
  .brand .sub {
    font-size: 12px;
    color: var(--muted);
  }
  .mode-switch {
    display: inline-flex;
    background: var(--panel-alt);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 3px;
    gap: 4px;
  }
  .mode-btn {
    border: none;
    background: transparent;
    color: var(--muted);
    padding: 6px 12px;
    border-radius: 6px;
    cursor: pointer;
    font-size: 13px;
    font-weight: 600;
  }
  .mode-btn.active {
    background: var(--accent);
    color: #020617;
  }
  .summary-strip {
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    padding: 10px 18px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 10px;
    justify-content: space-between;
  }
  .pills {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  .pill {
    font-size: 12px;
    font-weight: 600;
    padding: 3px 9px;
    border-radius: 999px;
    border: 1px solid var(--border);
    background: var(--panel-alt);
  }
  .pill.status-BLOCKED { border-color: var(--err); color: #fecaca; background: rgba(239,68,68,0.14); }
  .pill.status-READY_FOR_PASSAGE_BENCHMARK { border-color: var(--ok); color: #bbf7d0; background: rgba(34,197,94,0.14); }
  .pill.st-PENDING_TRANSCRIPTION { border-color: #64748b; color: #cbd5e1; }
  .pill.st-TRANSCRIBED { border-color: var(--draft); color: #bfdbfe; }
  .pill.st-PENDING_REVIEW { border-color: var(--review); color: #e9d5ff; }
  .pill.st-VERIFIED { border-color: var(--ok); color: #bbf7d0; }
  .pill.st-REJECTED { border-color: var(--err); color: #fecaca; }

  .nav-bar {
    background: var(--panel-alt);
    border-bottom: 1px solid var(--border);
    padding: 10px 18px;
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
    justify-content: space-between;
  }
  .nav-group {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  select, input[type="text"], textarea, button {
    font-family: inherit;
  }
  select, input[type="text"] {
    background: #0b1220;
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 13px;
  }
  button {
    background: var(--panel);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 6px 12px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }
  button:hover:not(:disabled) {
    border-color: var(--accent);
  }
  button:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  button.primary {
    background: var(--accent);
    color: #020617;
    border-color: var(--accent);
  }
  button.primary:hover:not(:disabled) { background: var(--accent-hover); }
  button.success {
    background: #16a34a;
    color: #ffffff;
    border-color: #16a34a;
  }
  button.danger {
    background: #dc2626;
    color: #ffffff;
    border-color: #dc2626;
  }
  button.warn {
    background: #d97706;
    color: #ffffff;
    border-color: #d97706;
  }

  .meta-banner {
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    padding: 10px 18px;
    display: flex;
    flex-wrap: wrap;
    gap: 16px;
    font-size: 13px;
  }
  .meta-item strong { color: var(--muted); font-weight: 600; margin-right: 4px; }
  .no-ocr-banner {
    margin-left: auto;
    color: #fde68a;
    background: rgba(245,158,11,0.12);
    border: 1px solid rgba(245,158,11,0.4);
    border-radius: 6px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 600;
  }

  .workspace {
    display: grid;
    grid-template-columns: minmax(340px, 1.05fr) minmax(360px, 1fr);
    gap: 14px;
    padding: 14px 18px;
    min-height: calc(100vh - 205px);
  }
  @media (max-width: 1020px) {
    .workspace { grid-template-columns: 1fr; }
  }
  .card {
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  .card-header {
    padding: 10px 14px;
    background: var(--panel-alt);
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    justify-content: space-between;
  }
  .card-title { font-size: 14px; font-weight: 700; }
  .image-viewport {
    flex: 1;
    min-height: 460px;
    max-height: 74vh;
    overflow: auto;
    background: #090d16;
    padding: 16px;
    display: flex;
    justify-content: center;
    align-items: flex-start;
  }
  .image-viewport img {
    display: block;
    background: #ffffff;
    box-shadow: 0 8px 24px rgba(0,0,0,0.65);
    image-rendering: auto;
  }
  .editor-body {
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    flex: 1;
  }
  .field-row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 10px;
  }
  label {
    display: block;
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 4px;
    font-weight: 600;
  }
  textarea#rawInput, textarea#reviewNotes {
    width: 100%;
    background: #090d16;
    color: #f8fafc;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px;
    font-family: "Nirmala UI", "Noto Sans Devanagari", "Kohinoor Devanagari", "Mangal", sans-serif;
    font-size: 17px;
    line-height: 1.65;
    resize: vertical;
  }
  textarea#rawInput { min-height: 240px; }
  textarea#rawInput[readonly] {
    background: #0d1424;
    color: #e2e8f0;
  }
  textarea#reviewNotes { min-height: 78px; font-size: 14px; }
  .preview-box {
    background: #0b1220;
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 12px;
    font-size: 13px;
    color: #cbd5e1;
  }
  .preview-box .preview-text {
    margin-top: 6px;
    font-family: "Nirmala UI", "Noto Sans Devanagari", sans-serif;
    font-size: 14px;
    color: #f1f5f9;
    word-break: break-word;
    max-height: 110px;
    overflow-y: auto;
  }
  .stats-line {
    display: flex;
    justify-content: space-between;
    font-size: 12px;
    color: var(--muted);
  }
  .alert {
    padding: 9px 12px;
    border-radius: 8px;
    font-size: 13px;
    display: none;
  }
  .alert.show { display: block; }
  .alert.error { background: rgba(239,68,68,0.15); border: 1px solid var(--err); color: #fecaca; }
  .alert.ok { background: rgba(34,197,94,0.14); border: 1px solid var(--ok); color: #bbf7d0; }
  .alert.warn { background: rgba(245,158,11,0.14); border: 1px solid var(--warn); color: #fde68a; }
  .action-row {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
  }
  .audit-trail {
    font-size: 12px;
    color: var(--muted);
    border-top: 1px solid var(--border);
    padding-top: 8px;
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 6px;
  }
  .hidden { display: none !important; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1>Project EUREKA — Phase 4C.5 Ground Truth Transcription &amp; Review</h1>
    <div class="sub" id="pilotDirLabel">Offline local workbench (127.0.0.1) — Canonical images &amp; PDFs read-only</div>
  </div>
  <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap;">
    <div class="mode-switch" role="group" aria-label="Workflow role mode">
      <button id="btnModeTranscribe" class="mode-btn active" type="button">1. Transcribe Mode</button>
      <button id="btnModeReview" class="mode-btn" type="button">2. Independent Review Mode</button>
    </div>
    <button id="btnExportAll" type="button">Export CSV &amp; Manifests</button>
  </div>
</header>

<section class="summary-strip">
  <div class="pills" id="summaryPills"></div>
  <div class="pills" id="exportStatusLabel" style="font-size:12px; color:#94a3b8;"></div>
</section>

<section class="nav-bar">
  <div class="nav-group">
    <button id="btnPrev" type="button">&larr; Previous</button>
    <span id="indexLabel" style="font-size:13px; font-weight:700; min-width:70px; text-align:center;">0 / 0</span>
    <button id="btnNext" type="button">Next &rarr;</button>
    <select id="passageSelect" style="min-width:310px;" aria-label="Select passage"></select>
  </div>
  <div class="nav-group">
    <label for="filterPub" style="margin:0;">Publication:</label>
    <select id="filterPub">
      <option value="ALL">All</option>
    </select>
    <label for="filterStatus" style="margin:0;">Status:</label>
    <select id="filterStatus">
      <option value="ALL">All</option>
      <option value="PENDING_TRANSCRIPTION">PENDING_TRANSCRIPTION</option>
      <option value="TRANSCRIBED">TRANSCRIBED</option>
      <option value="PENDING_REVIEW">PENDING_REVIEW</option>
      <option value="VERIFIED">VERIFIED</option>
      <option value="REJECTED">REJECTED</option>
    </select>
  </div>
</section>

<section class="meta-banner" id="metaBanner">
  <div class="meta-item"><strong>Passage ID:</strong> <span id="metaPassageId">-</span></div>
  <div class="meta-item"><strong>Publication:</strong> <span id="metaPublication">-</span></div>
  <div class="meta-item"><strong>PDF Page:</strong> <span id="metaPdfPage">-</span></div>
  <div class="meta-item"><strong>Printed Page:</strong> <span id="metaPrintedPage">-</span></div>
  <div class="meta-item"><strong>Type:</strong> <span id="metaType">-</span></div>
  <div class="meta-item"><strong>Crop Size:</strong> <span id="metaDims">-</span></div>
  <div class="meta-item"><strong>Status:</strong> <span id="metaStatusPill" class="pill">-</span></div>
  <div class="no-ocr-banner">Zero OCR Text Shown — Direct Visual Reading Only</div>
</section>

<main class="workspace">
  <section class="card">
    <div class="card-header">
      <div class="card-title">Original 300 DPI RGB Passage Crop (Unenhanced)</div>
      <div class="nav-group">
        <button type="button" id="zoomFit">Fit Width</button>
        <button type="button" id="zoomOut">-</button>
        <button type="button" id="zoom100">100%</button>
        <button type="button" id="zoom150">150%</button>
        <button type="button" id="zoomIn">+</button>
        <span id="zoomLabel" style="font-size:12px; color:#94a3b8; min-width:52px; text-align:right;">Fit</span>
      </div>
    </div>
    <div style="padding:8px 14px; font-size:12px; color:#94a3b8; border-bottom:1px solid var(--border); display:flex; flex-wrap:wrap; gap:14px;">
      <span><strong>Description:</strong> <span id="metaDescription">-</span></span>
      <span><strong>Crop SHA-256:</strong> <code id="metaSha">-</code></span>
    </div>
    <div class="image-viewport" id="imageViewport">
      <img id="cropImage" alt="Unenhanced 300 DPI passage crop" />
    </div>
  </section>

  <section class="card">
    <div class="card-header">
      <div class="card-title" id="editorHeaderTitle">Human Marathi Transcription</div>
      <span id="roleLockBadge" style="font-size:12px; color:#94a3b8;">Raw NFC preserved separately from scoring text</span>
    </div>
    <div class="editor-body">
      <div id="alertBox" class="alert"></div>

      <div class="field-row">
        <div>
          <label for="transcriberIdInput">Transcriber Identity (Pass 1)</label>
          <input type="text" id="transcriberIdInput" placeholder="e.g. human_transcriber_01" />
        </div>
        <div>
          <label for="reviewerIdInput">Independent Reviewer Identity (Pass 2)</label>
          <input type="text" id="reviewerIdInput" placeholder="Must differ from Transcriber ID" />
        </div>
      </div>

      <div>
        <div class="stats-line">
          <label for="rawInput" style="margin:0;">Raw Marathi Transcription (Unicode Devanagari, line breaks &amp; punctuation intact)</label>
          <span id="rawCountLabel">0 chars</span>
        </div>
        <textarea id="rawInput" spellcheck="false" lang="mr"
          placeholder="Read directly from the 300 DPI passage crop on the left. Preserve exact printed Marathi spelling, matras, conjuncts, numerals, English terms, and punctuation."></textarea>
      </div>

      <div class="preview-box">
        <div class="stats-line">
          <strong>Normalized Scoring Text Preview (Unicode NFC, single-line collapsed whitespace, zero-width stripped)</strong>
          <span id="normCountLabel">0 chars</span>
        </div>
        <div class="preview-text" id="normPreview">-</div>
      </div>

      <div>
        <label for="reviewNotes">Review Notes (Required on REJECTED; optional on VERIFIED)</label>
        <textarea id="reviewNotes" placeholder="Independent reviewer comments or rejection correction instructions..."></textarea>
      </div>

      <div id="transcribeActions" class="action-row">
        <button id="btnSaveDraft" class="primary" type="button">Save Draft (TRANSCRIBED)</button>
        <button id="btnSubmitReview" class="warn" type="button">Submit for Independent Review (PENDING_REVIEW)</button>
        <span style="font-size:12px; color:#94a3b8;">Shortcut: Ctrl+S saves draft. Automatic VERIFIED transition is disabled.</span>
      </div>

      <div id="reviewActions" class="action-row hidden">
        <button id="btnVerify" class="success" type="button">Approve &amp; Mark VERIFIED</button>
        <button id="btnReject" class="danger" type="button">Reject Back to Transcriber (REJECTED)</button>
        <button id="btnReopen" type="button">Reopen VERIFIED / REJECTED</button>
      </div>

      <div class="audit-trail" id="auditTrail">
        <div><strong>Template JSON:</strong> <span id="auditJson">-</span></div>
        <div><strong>Transcribed At:</strong> <span id="auditTranscribedAt">-</span></div>
        <div><strong>Reviewed At:</strong> <span id="auditReviewedAt">-</span></div>
      </div>
    </div>
  </section>
</main>

<script>
(() => {
  const state = {
    allPassages: [],
    filteredPassages: [],
    summary: null,
    currentId: null,
    mode: "transcribe", // "transcribe" | "review"
    zoomMode: "fit",    // "fit" | number scale e.g. 1.0, 1.5
    dirty: false,
  };

  const els = {
    pilotDirLabel: document.getElementById("pilotDirLabel"),
    btnModeTranscribe: document.getElementById("btnModeTranscribe"),
    btnModeReview: document.getElementById("btnModeReview"),
    btnExportAll: document.getElementById("btnExportAll"),
    summaryPills: document.getElementById("summaryPills"),
    exportStatusLabel: document.getElementById("exportStatusLabel"),
    btnPrev: document.getElementById("btnPrev"),
    btnNext: document.getElementById("btnNext"),
    indexLabel: document.getElementById("indexLabel"),
    passageSelect: document.getElementById("passageSelect"),
    filterPub: document.getElementById("filterPub"),
    filterStatus: document.getElementById("filterStatus"),
    metaPassageId: document.getElementById("metaPassageId"),
    metaPublication: document.getElementById("metaPublication"),
    metaPdfPage: document.getElementById("metaPdfPage"),
    metaPrintedPage: document.getElementById("metaPrintedPage"),
    metaType: document.getElementById("metaType"),
    metaDims: document.getElementById("metaDims"),
    metaStatusPill: document.getElementById("metaStatusPill"),
    metaDescription: document.getElementById("metaDescription"),
    metaSha: document.getElementById("metaSha"),
    cropImage: document.getElementById("cropImage"),
    zoomFit: document.getElementById("zoomFit"),
    zoomOut: document.getElementById("zoomOut"),
    zoom100: document.getElementById("zoom100"),
    zoom150: document.getElementById("zoom150"),
    zoomIn: document.getElementById("zoomIn"),
    zoomLabel: document.getElementById("zoomLabel"),
    editorHeaderTitle: document.getElementById("editorHeaderTitle"),
    roleLockBadge: document.getElementById("roleLockBadge"),
    alertBox: document.getElementById("alertBox"),
    transcriberIdInput: document.getElementById("transcriberIdInput"),
    reviewerIdInput: document.getElementById("reviewerIdInput"),
    rawInput: document.getElementById("rawInput"),
    rawCountLabel: document.getElementById("rawCountLabel"),
    normCountLabel: document.getElementById("normCountLabel"),
    normPreview: document.getElementById("normPreview"),
    reviewNotes: document.getElementById("reviewNotes"),
    transcribeActions: document.getElementById("transcribeActions"),
    reviewActions: document.getElementById("reviewActions"),
    btnSaveDraft: document.getElementById("btnSaveDraft"),
    btnSubmitReview: document.getElementById("btnSubmitReview"),
    btnVerify: document.getElementById("btnVerify"),
    btnReject: document.getElementById("btnReject"),
    btnReopen: document.getElementById("btnReopen"),
    auditJson: document.getElementById("auditJson"),
    auditTranscribedAt: document.getElementById("auditTranscribedAt"),
    auditReviewedAt: document.getElementById("auditReviewedAt"),
  };

  function showAlert(kind, msg) {
    if (!msg) {
      els.alertBox.className = "alert";
      els.alertBox.textContent = "";
      return;
    }
    els.alertBox.className = `alert show ${kind}`;
    els.alertBox.textContent = msg;
  }

  async function apiJson(url, options = {}) {
    const resp = await fetch(url, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const data = await resp.json();
    if (!resp.ok) {
      throw new Error(data.error || `HTTP ${resp.status}`);
    }
    return data;
  }

  function applyZoom() {
    const img = els.cropImage;
    if (!img.naturalWidth) return;
    if (state.zoomMode === "fit") {
      img.style.width = "100%";
      img.style.height = "auto";
      els.zoomLabel.textContent = "Fit";
    } else {
      const pxWidth = Math.round(img.naturalWidth * state.zoomMode);
      img.style.width = `${pxWidth}px`;
      img.style.height = "auto";
      els.zoomLabel.textContent = `${Math.round(state.zoomMode * 100)}%`;
    }
  }

  function renderSummary() {
    const s = state.summary;
    if (!s) return;
    const pills = [
      `<span class="pill status-${s.status}">Benchmark Readiness: ${s.status}</span>`,
      `<span class="pill">Verified: ${s.verified_count} / ${s.total_passages}</span>`,
    ];
    for (const st of ["PENDING_TRANSCRIPTION", "TRANSCRIBED", "PENDING_REVIEW", "VERIFIED", "REJECTED"]) {
      pills.push(`<span class="pill st-${st}">${st}: ${s.status_counts[st] || 0}</span>`);
    }
    els.summaryPills.innerHTML = pills.join("");
  }

  function populatePublicationFilter() {
    const prev = els.filterPub.value || "ALL";
    const pubs = Array.from(new Set(state.allPassages.map(p => p.publication)));
    els.filterPub.innerHTML = `<option value="ALL">All (${state.allPassages.length})</option>` +
      pubs.map(p => `<option value="${p}">${p}</option>`).join("");
    if (pubs.includes(prev)) els.filterPub.value = prev;
  }

  function applyFilters(keepCurrent = true) {
    const pub = els.filterPub.value;
    const st = els.filterStatus.value;
    state.filteredPassages = state.allPassages.filter(p => {
      if (pub !== "ALL" && p.publication !== pub) return false;
      if (st !== "ALL" && p.verification_status !== st) return false;
      return true;
    });
    els.passageSelect.innerHTML = state.filteredPassages.map((p, idx) =>
      `<option value="${p.passage_id}">${idx + 1}. [${p.verification_status}] ${p.passage_id} (${p.publication} p.${p.pdf_page_number})</option>`
    ).join("");

    if (state.filteredPassages.length === 0) {
      state.currentId = null;
      renderCurrentPassage();
      return;
    }
    if (!keepCurrent || !state.filteredPassages.some(p => p.passage_id === state.currentId)) {
      state.currentId = state.filteredPassages[0].passage_id;
    }
    els.passageSelect.value = state.currentId;
    renderCurrentPassage();
  }

  function currentPassage() {
    return state.filteredPassages.find(p => p.passage_id === state.currentId) || null;
  }

  function updateModeControls() {
    const p = currentPassage();
    const isReview = state.mode === "review";
    els.btnModeTranscribe.classList.toggle("active", !isReview);
    els.btnModeReview.classList.toggle("active", isReview);
    els.transcribeActions.classList.toggle("hidden", isReview);
    els.reviewActions.classList.toggle("hidden", !isReview);

    if (!p) {
      els.rawInput.readOnly = true;
      return;
    }
    const status = p.verification_status;
    if (isReview) {
      els.editorHeaderTitle.textContent = "Independent Pass 2 Review (Read-Only Transcription)";
      els.roleLockBadge.textContent = "Reviewer identity must differ from Transcriber ID";
      els.rawInput.readOnly = true;
      els.transcriberIdInput.readOnly = true;
      els.reviewerIdInput.readOnly = false;
      els.reviewNotes.readOnly = false;
      const inPendingReview = status === "PENDING_REVIEW";
      els.btnVerify.disabled = !inPendingReview;
      els.btnReject.disabled = !inPendingReview;
      els.btnReopen.disabled = !(status === "VERIFIED" || status === "REJECTED");
    } else {
      els.editorHeaderTitle.textContent = "Human Marathi Transcription (Pass 1)";
      els.roleLockBadge.textContent = status === "VERIFIED"
        ? "VERIFIED — locked (switch to Independent Review to reopen)"
        : "Raw NFC preserved separately from scoring text";
      els.rawInput.readOnly = (status === "VERIFIED");
      els.transcriberIdInput.readOnly = (status === "VERIFIED");
      els.reviewerIdInput.readOnly = true;
      els.reviewNotes.readOnly = true;
      els.btnSaveDraft.disabled = (status === "VERIFIED");
      els.btnSubmitReview.disabled = (status === "VERIFIED");
    }
  }

  async function refreshNormPreview() {
    const raw = els.rawInput.value || "";
    els.rawCountLabel.textContent = `${raw.length} chars`;
    try {
      const res = await apiJson("/api/normalize-preview", {
        method: "POST",
        body: JSON.stringify({ raw_transcription: raw }),
      });
      els.normPreview.textContent = res.normalized_scoring_text || "(empty)";
      els.normCountLabel.textContent = `${res.normalized_scoring_text.length} chars`;
    } catch (_) {
      // ignore transient preview failures
    }
  }

  function renderCurrentPassage() {
    const idx = state.filteredPassages.findIndex(p => p.passage_id === state.currentId);
    const total = state.filteredPassages.length;
    els.indexLabel.textContent = total ? `${idx + 1} / ${total}` : "0 / 0";
    els.btnPrev.disabled = idx <= 0;
    els.btnNext.disabled = idx < 0 || idx >= total - 1;

    const p = currentPassage();
    if (!p) {
      els.metaPassageId.textContent = "-";
      els.metaPublication.textContent = "-";
      els.metaPdfPage.textContent = "-";
      els.metaPrintedPage.textContent = "-";
      els.metaType.textContent = "-";
      els.metaDims.textContent = "-";
      els.metaDescription.textContent = "-";
      els.metaSha.textContent = "-";
      els.metaStatusPill.textContent = "-";
      els.metaStatusPill.className = "pill";
      els.cropImage.removeAttribute("src");
      els.rawInput.value = "";
      els.normPreview.textContent = "-";
      els.reviewNotes.value = "";
      updateModeControls();
      return;
    }

    els.metaPassageId.textContent = p.passage_id;
    els.metaPublication.textContent = `${p.publication} (${p.edition_date}, ${p.regional_edition})`;
    els.metaPdfPage.textContent = String(p.pdf_page_number);
    els.metaPrintedPage.textContent = String(p.printed_page_number);
    els.metaType.textContent = p.passage_type;
    els.metaDims.textContent = `${p.crop_width_px}x${p.crop_height_px} px ${JSON.stringify(p.crop_box_px_300dpi)}`;
    els.metaDescription.textContent = p.description || "-";
    els.metaSha.textContent = p.crop_image_sha256;
    els.metaStatusPill.textContent = p.verification_status;
    els.metaStatusPill.className = `pill st-${p.verification_status}`;

    els.cropImage.src = `/api/image/${encodeURIComponent(p.passage_id)}?t=${Date.now()}`;
    els.rawInput.value = p.raw_transcription || "";
    els.rawCountLabel.textContent = `${els.rawInput.value.length} chars`;
    els.normPreview.textContent = p.normalized_scoring_text || "(empty)";
    els.normCountLabel.textContent = `${(p.normalized_scoring_text || "").length} chars`;

    const savedTranscriber = localStorage.getItem("eureka_gt_transcriber_id") || "";
    const savedReviewer = localStorage.getItem("eureka_gt_reviewer_id") || "";
    els.transcriberIdInput.value = p.transcriber_id || savedTranscriber;
    els.reviewerIdInput.value = p.reviewer_id || savedReviewer;
    els.reviewNotes.value = p.review_notes || "";

    els.auditJson.textContent = `${p.passage_id}.json`;
    els.auditTranscribedAt.textContent = p.transcribed_at || "not transcribed yet";
    els.auditReviewedAt.textContent = p.reviewed_at || "not reviewed yet";

    state.dirty = false;
    updateModeControls();

    if (p.verification_status === "REJECTED" && p.review_notes) {
      showAlert("warn", `Rejected by reviewer (${p.reviewer_id || "unknown"}): ${p.review_notes}`);
    } else if (state.mode === "review" && p.verification_status !== "PENDING_REVIEW") {
      showAlert("warn", `Passage is currently ${p.verification_status}. Only PENDING_REVIEW passages can be verified or rejected.`);
    } else {
      showAlert("", "");
    }
  }

  async function loadAll(preserveId = true) {
    const data = await apiJson("/api/passages");
    state.allPassages = data.passages;
    state.summary = data.summary;
    els.pilotDirLabel.textContent = `Offline Local Workbench (${data.pilot_dir}) — Canonical images & PDFs read-only`;
    els.exportStatusLabel.textContent = `Progress CSV & Readiness Manifest synchronized`;
    renderSummary();
    populatePublicationFilter();
    applyFilters(preserveId);
  }

  function confirmNavigateIfDirty() {
    if (!state.dirty) return true;
    return window.confirm("You have unsaved transcription edits. Discard changes and move to another passage?");
  }

  async function saveTranscription(submitForReview) {
    const p = currentPassage();
    if (!p) return;
    const tid = els.transcriberIdInput.value.trim();
    if (tid) localStorage.setItem("eureka_gt_transcriber_id", tid);
    try {
      const res = await apiJson(`/api/passages/${encodeURIComponent(p.passage_id)}/save`, {
        method: "POST",
        body: JSON.stringify({
          raw_transcription: els.rawInput.value,
          transcriber_id: tid,
          submit_for_review: submitForReview,
        }),
      });
      await loadAll(true);
      showAlert("ok", `Saved ${res.passage.passage_id} as ${res.passage.verification_status}. CSV & manifest exported.`);
    } catch (err) {
      showAlert("error", err.message);
    }
  }

  async function submitReview(decision) {
    const p = currentPassage();
    if (!p) return;
    const rid = els.reviewerIdInput.value.trim();
    if (rid) localStorage.setItem("eureka_gt_reviewer_id", rid);
    try {
      const res = await apiJson(`/api/passages/${encodeURIComponent(p.passage_id)}/review`, {
        method: "POST",
        body: JSON.stringify({
          decision,
          reviewer_id: rid,
          review_notes: els.reviewNotes.value,
        }),
      });
      await loadAll(true);
      showAlert("ok", `Recorded independent review decision ${res.passage.verification_status} by ${rid}.`);
    } catch (err) {
      showAlert("error", err.message);
    }
  }

  async function reopenPassage() {
    const p = currentPassage();
    if (!p) return;
    try {
      const res = await apiJson(`/api/passages/${encodeURIComponent(p.passage_id)}/reopen`, {
        method: "POST",
        body: JSON.stringify({
          target_status: "PENDING_REVIEW",
          notes: els.reviewNotes.value,
        }),
      });
      await loadAll(true);
      showAlert("ok", `Reopened ${res.passage.passage_id} -> ${res.passage.verification_status}.`);
    } catch (err) {
      showAlert("error", err.message);
    }
  }

  els.cropImage.addEventListener("load", applyZoom);
  els.zoomFit.addEventListener("click", () => { state.zoomMode = "fit"; applyZoom(); });
  els.zoom100.addEventListener("click", () => { state.zoomMode = 1.0; applyZoom(); });
  els.zoom150.addEventListener("click", () => { state.zoomMode = 1.5; applyZoom(); });
  els.zoomIn.addEventListener("click", () => {
    const cur = state.zoomMode === "fit" ? 1.0 : state.zoomMode;
    state.zoomMode = Math.min(3.0, Number((cur + 0.25).toFixed(2)));
    applyZoom();
  });
  els.zoomOut.addEventListener("click", () => {
    const cur = state.zoomMode === "fit" ? 1.0 : state.zoomMode;
    state.zoomMode = Math.max(0.4, Number((cur - 0.25).toFixed(2)));
    applyZoom();
  });

  els.btnModeTranscribe.addEventListener("click", () => {
    state.mode = "transcribe";
    updateModeControls();
  });
  els.btnModeReview.addEventListener("click", () => {
    state.mode = "review";
    updateModeControls();
  });

  els.filterPub.addEventListener("change", () => applyFilters(false));
  els.filterStatus.addEventListener("change", () => applyFilters(false));
  els.passageSelect.addEventListener("change", () => {
    if (!confirmNavigateIfDirty()) {
      els.passageSelect.value = state.currentId;
      return;
    }
    state.currentId = els.passageSelect.value;
    renderCurrentPassage();
  });

  els.btnPrev.addEventListener("click", () => {
    if (!confirmNavigateIfDirty()) return;
    const idx = state.filteredPassages.findIndex(p => p.passage_id === state.currentId);
    if (idx > 0) {
      state.currentId = state.filteredPassages[idx - 1].passage_id;
      els.passageSelect.value = state.currentId;
      renderCurrentPassage();
    }
  });
  els.btnNext.addEventListener("click", () => {
    if (!confirmNavigateIfDirty()) return;
    const idx = state.filteredPassages.findIndex(p => p.passage_id === state.currentId);
    if (idx >= 0 && idx < state.filteredPassages.length - 1) {
      state.currentId = state.filteredPassages[idx + 1].passage_id;
      els.passageSelect.value = state.currentId;
      renderCurrentPassage();
    }
  });

  let previewTimer = null;
  els.rawInput.addEventListener("input", () => {
    state.dirty = true;
    clearTimeout(previewTimer);
    previewTimer = setTimeout(refreshNormPreview, 120);
  });

  els.btnSaveDraft.addEventListener("click", () => saveTranscription(false));
  els.btnSubmitReview.addEventListener("click", () => saveTranscription(true));
  els.btnVerify.addEventListener("click", () => submitReview("VERIFIED"));
  els.btnReject.addEventListener("click", () => submitReview("REJECTED"));
  els.btnReopen.addEventListener("click", reopenPassage);

  els.btnExportAll.addEventListener("click", async () => {
    try {
      const res = await apiJson("/api/export", { method: "POST", body: "{}" });
      state.summary = res.summary;
      renderSummary();
      showAlert("ok", `Exported progress CSV and manifests (${res.summary.verified_count}/${res.summary.total_passages} verified; status=${res.summary.status}).`);
    } catch (err) {
      showAlert("error", err.message);
    }
  });

  document.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "s") {
      ev.preventDefault();
      if (state.mode === "transcribe") saveTranscription(false);
    }
  });

  loadAll(false).catch(err => showAlert("error", `Failed to load workbench: ${err.message}`));
})();
</script>
</body>
</html>
"""


def make_handler_class(store: GroundTruthWorkflowStore) -> type[BaseHTTPRequestHandler]:
    """Create a request handler bound to a specific GroundTruthWorkflowStore instance."""

    class WorkbenchHandler(BaseHTTPRequestHandler):
        server_version = "EurekaGroundTruthWorkbench/1.0"

        def log_message(self, format: str, *args: Any) -> None:  # pragma: no cover - quiet server logs
            pass

        def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html_text: str) -> None:
            body = html_text.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise WorkflowValidationError(f"Malformed JSON request body: {exc}") from exc
            if not isinstance(data, dict):
                raise WorkflowValidationError("JSON body must be an object.")
            return data

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            try:
                if path in {"/", "/index.html"}:
                    self._send_html(WORKBENCH_HTML)
                    return

                if path == "/api/passages":
                    passages = store.list_passages()
                    summary = store.compute_summary(passages)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "pilot_dir": str(store.pilot_dir),
                            "allowed_statuses": list(ALLOWED_VERIFICATION_STATUSES),
                            "summary": summary,
                            "passages": passages,
                        },
                    )
                    return

                if path.startswith("/api/passages/"):
                    passage_id = urllib.parse.unquote(path[len("/api/passages/") :])
                    passage = store.get_passage(passage_id)
                    self._send_json(HTTPStatus.OK, {"passage": passage})
                    return

                if path.startswith("/api/image/"):
                    passage_id = urllib.parse.unquote(path[len("/api/image/") :])
                    img_path = store.get_crop_image_path(passage_id)
                    img_bytes = img_path.read_bytes()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(img_bytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(img_bytes)
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {html.escape(path)}"})
            except WorkflowNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except WorkflowValidationError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # pragma: no cover
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

        def do_POST(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()

                if path == "/api/normalize-preview":
                    raw = body.get("raw_transcription", "")
                    if not isinstance(raw, str):
                        raise WorkflowValidationError("raw_transcription must be a string.")
                    raw_nfc = normalize_nfc(raw)
                    norm = normalize_for_evaluation(raw_nfc, rules=EVAL_RULES)
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "raw_transcription_nfc": raw_nfc,
                            "normalized_scoring_text": norm,
                        },
                    )
                    return

                if path == "/api/export":
                    summary = store.export_all()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "summary": summary,
                            "progress_csv_path": str(store.progress_csv_path),
                            "passage_crop_manifest_path": str(store.crop_manifest_path),
                            "input_manifest_path": str(store.input_manifest_path),
                        },
                    )
                    return

                if path.startswith("/api/passages/") and path.endswith("/save"):
                    passage_id = urllib.parse.unquote(path[len("/api/passages/") : -len("/save")])
                    if body.get("verification_status") == "VERIFIED":
                        raise WorkflowValidationError(
                            "Automatic transition to VERIFIED on transcription save is prohibited."
                        )
                    updated = store.save_transcription(
                        passage_id,
                        raw_transcription=body.get("raw_transcription", ""),
                        transcriber_id=body.get("transcriber_id", ""),
                        submit_for_review=bool(body.get("submit_for_review", False)),
                    )
                    summary = store.compute_summary()
                    self._send_json(HTTPStatus.OK, {"passage": updated, "summary": summary})
                    return

                if path.startswith("/api/passages/") and path.endswith("/review"):
                    passage_id = urllib.parse.unquote(path[len("/api/passages/") : -len("/review")])
                    updated = store.review_passage(
                        passage_id,
                        decision=str(body.get("decision") or ""),
                        reviewer_id=str(body.get("reviewer_id") or ""),
                        review_notes=str(body.get("review_notes") or ""),
                    )
                    summary = store.compute_summary()
                    self._send_json(HTTPStatus.OK, {"passage": updated, "summary": summary})
                    return

                if path.startswith("/api/passages/") and path.endswith("/reopen"):
                    passage_id = urllib.parse.unquote(path[len("/api/passages/") : -len("/reopen")])
                    updated = store.reopen_passage(
                        passage_id,
                        target_status=str(body.get("target_status") or "PENDING_REVIEW"),
                        notes=str(body.get("notes") or ""),
                    )
                    summary = store.compute_summary()
                    self._send_json(HTTPStatus.OK, {"passage": updated, "summary": summary})
                    return

                self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Unknown route: {html.escape(path)}"})
            except WorkflowNotFoundError as exc:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
            except WorkflowValidationError as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            except Exception as exc:  # pragma: no cover
                self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})

    return WorkbenchHandler


def create_workbench_server(
    pilot_dir: Path | str | None = None,
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
) -> tuple[ThreadingHTTPServer, GroundTruthWorkflowStore]:
    """Instantiate the offline ThreadingHTTPServer bound to localhost only."""
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError(f"Offline workbench must bind to loopback only, got {host!r}")
    store = GroundTruthWorkflowStore(pilot_dir=pilot_dir)
    server = ThreadingHTTPServer((host, port), make_handler_class(store))
    return server, store


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Offline Phase 4C.5 Marathi human transcription & independent review workbench."
    )
    parser.add_argument(
        "--pilot-dir",
        type=Path,
        default=get_default_pilot_dir(),
        help="External benchmark_pilot directory (default: %%LOCALAPPDATA%%\\EUREKA_DATASET_CATALOG\\benchmark_pilot).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Loopback bind host (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="Local HTTP port (default: 8765).")
    parser.add_argument("--open-browser", action="store_true", help="Open workbench URL in default browser.")
    parser.add_argument(
        "--export-only",
        action="store_true",
        help="Export ground_truth_progress.csv & readiness manifests and exit.",
    )
    args = parser.parse_args(argv)

    if args.export_only:
        store = GroundTruthWorkflowStore(args.pilot_dir)
        summary = store.export_all()
        print(json.dumps(summary, indent=2))
        return 0

    server, _store = create_workbench_server(args.pilot_dir, host=args.host, port=args.port)
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}/"
    print(f"Phase 4C.5 Offline Ground Truth Workbench serving {args.pilot_dir}")
    print(f"URL: {url}")
    print("Zero OCR output displayed. Press Ctrl+C to stop.")
    if args.open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping workbench.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
