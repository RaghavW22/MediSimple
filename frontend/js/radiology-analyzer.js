/**
 * js/radiology-analyzer.js
 * X-ray and CT scan analyzer. Share the current report text with dashboard chat.
 */
(function () {
  const API_BASE = '';

  let selectedModality = "Auto-Detect";
  let currentFile = null;
  let currentImg = null;
  function updateChatReport(analysis) {
    let detail = null;
    if (analysis) {
      const { modality, bodyPart, overallStatus, headline, simpleExplanation, findings, nextSteps } = analysis;
      detail = {
        modality, bodyPart, overallStatus, headline, simpleExplanation, nextSteps,
        findings: findings.map(({ region, status, explanation }) => ({ region, status, explanation }))
      };
    }
    document.dispatchEvent(new CustomEvent("medisimple:scan", { detail }));
  }
  let densityChart = null;
  let regionChart = null;
  let showHeatmap = false;
  let invertMode = false;

  function statusMeta(status) {
    const s = String(status || "").toLowerCase();
    if (s === "normal") return { label: "NORMAL", color: "#16a34a", bg: "rgba(22,163,74,0.12)" };
    if (s === "urgent") return { label: "PRIORITY REVIEW", color: "#dc2626", bg: "rgba(220,38,38,0.12)" };
    return { label: "NEEDS REVIEW", color: "#d97706", bg: "rgba(217,119,6,0.12)" };
  }

  function renderScanCanvas() {
    const canvas = document.getElementById("radScanCanvas");
    if (!canvas || !currentImg) return;

    const maxW = 540;
    const scale = Math.min(1, maxW / currentImg.width);
    canvas.width = Math.max(240, Math.round(currentImg.width * scale));
    canvas.height = Math.max(200, Math.round(currentImg.height * scale));

    const ctx = canvas.getContext("2d");
    const bright = document.getElementById("radBright")?.value || 100;
    const contrast = document.getElementById("radContrast")?.value || 100;

    ctx.save();
    ctx.filter = `brightness(${bright}%) contrast(${contrast}%) invert(${invertMode ? 100 : 0}%)`;
    ctx.drawImage(currentImg, 0, 0, canvas.width, canvas.height);
    ctx.restore();

    // False-color thermal density heatmap overlay using real pixel brightness
    if (showHeatmap) {
      const imgData = ctx.getImageData(0, 0, canvas.width, canvas.height);
      const d = imgData.data;
      for (let i = 0; i < d.length; i += 4) {
        const lum = (d[i] + d[i + 1] + d[i + 2]) / 3;
        // Map luminance to subtle blue -> cyan -> yellow -> red tint
        let r = 0, g = 0, b = 0;
        if (lum < 85) {
          b = 180; g = Math.round((lum / 85) * 140);
        } else if (lum < 170) {
          g = 210; b = Math.round(180 - ((lum - 85) / 85) * 180); r = Math.round(((lum - 85) / 85) * 230);
        } else {
          r = 255; g = Math.round(210 - ((lum - 170) / 85) * 170);
        }
        d[i] = Math.round(d[i] * 0.55 + r * 0.45);
        d[i + 1] = Math.round(d[i + 1] * 0.55 + g * 0.45);
        d[i + 2] = Math.round(d[i + 2] * 0.55 + b * 0.45);
      }
      ctx.putImageData(imgData, 0, 0);
    }
  }

  function renderCharts(analysis) {
    if (typeof Chart === "undefined") return;

    const dCtx = document.getElementById("radDensityChart");
    const rCtx = document.getElementById("radRegionChart");

    if (densityChart) densityChart.destroy();
    if (regionChart) regionChart.destroy();

    const dist = analysis.imageStats?.densityDistribution || { airOrLow: 33, softTissue: 34, boneOrDense: 33 };
    if (dCtx) {
      densityChart = new Chart(dCtx, {
        type: "doughnut",
        data: {
          labels: ["Air / Low Density", "Soft Tissue", "Bone / Dense"],
          datasets: [{
            data: [dist.airOrLow, dist.softTissue, dist.boneOrDense],
            backgroundColor: ["#0ea5e9", "#6366f1", "#f59e0b"],
            borderWidth: 0
          }]
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 11 } } },
            title: { display: true, text: "Scan Density Distribution (%)", font: { size: 13 } }
          }
        }
      });
    }

    const findings = Array.isArray(analysis.findings) ? analysis.findings : [];
    if (rCtx && findings.length > 0) {
      regionChart = new Chart(rCtx, {
        type: "bar",
        data: {
          labels: findings.map((f) => f.region || "Region"),
          datasets: [{
            label: "Region Clarity / Health Score",
            data: findings.map((f) => Number(f.score) || 0),
            backgroundColor: findings.map((f) => statusMeta(f.status).color),
            borderRadius: 6
          }]
        },
        options: {
          indexAxis: "y",
          responsive: true,
          maintainAspectRatio: false,
          scales: { x: { min: 0, max: 100 } },
          plugins: {
            legend: { display: false },
            title: { display: true, text: "Anatomical Region Scores", font: { size: 13 } }
          }
        }
      });
    }
  }

  function renderResults(analysis) {
    updateChatReport(analysis);
    renderScanCanvas();

    const out = document.getElementById("radResultsPanel");
    if (!out) return;
    out.style.display = "block";

    const meta = statusMeta(analysis.overallStatus);
    const badge = document.getElementById("radStatusBadge");
    if (badge) {
      badge.textContent = meta.label;
      badge.style.color = meta.color;
      badge.style.background = meta.bg;
    }

    const setTxt = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };

    setTxt("radModalityTag", `${analysis.modality || "Scan"} • ${analysis.bodyPart || "General"}`);
    setTxt("radConfidenceText", Number.isFinite(analysis.confidence) ? analysis.confidence + "% AI confidence" : "");
    setTxt("radHeadline", analysis.headline || "Scan Analysis Complete");
    setTxt("radSimpleExplanation", analysis.simpleExplanation || "");

    const stats = analysis.imageStats;
    if (stats) {
      setTxt("radPixelMeta", `${stats.width}×${stats.height}px • Contrast σ=${stats.contrastStd} • Brightness=${stats.meanBrightness}`);
    }

    const findingsWrap = document.getElementById("radFindingsList");
    if (findingsWrap) {
      findingsWrap.innerHTML = "";
      (analysis.findings || []).forEach((f) => {
        const fm = statusMeta(f.status);
        const card = document.createElement("div");
        card.style.cssText = "padding:12px 14px;border-radius:12px;border:1px solid var(--border,#e2e8f0);background:var(--off-white,#f8fafc);";
        card.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
            <strong style="font-size:13.5px;color:var(--text-main,#0f172a);"></strong>
            <span style="font-size:11px;font-weight:700;padding:2px 8px;border-radius:999px;color:${fm.color};background:${fm.bg};">${fm.label}</span>
          </div>
          <p style="margin:0;font-size:13px;color:var(--text-secondary,#475569);line-height:1.45;"></p>
        `;
        card.querySelector("strong").textContent = f.region || "Region";
        card.querySelector("p").textContent = f.explanation || "";
        findingsWrap.appendChild(card);
      });
    }

    const stepsWrap = document.getElementById("radNextSteps");
    if (stepsWrap) {
      stepsWrap.innerHTML = "";
      (analysis.nextSteps || []).forEach((s) => {
        const li = document.createElement("li");
        li.textContent = s;
        li.style.marginBottom = "4px";
        stepsWrap.appendChild(li);
      });
    }

    renderCharts(analysis);
  }

  async function runScanAnalysis() {
    if (!currentFile) return;
    const submittedFile = currentFile;
    updateChatReport(null);
    document.getElementById("radResultsPanel").style.display = "none";
    const btn = document.getElementById("radAnalyzeBtn");
    const status = document.getElementById("radUploadStatus");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "🧠  Analyzing scan...";
    }
    if (status) {
      status.style.color = "#2563eb";
      status.textContent = "Analyzing your scan. If the service is busy, we’ll retry automatically.";
    }

    try {
      const form = new FormData();
      form.append("scan", currentFile);
      form.append("modality", selectedModality);

      const res = await fetch(`${API_BASE}/api/analyze-scan`, { method: "POST", body: form });
      if (currentFile !== submittedFile) return;
      if (!res.headers.get("content-type")?.includes("application/json")) {
        throw new Error(res.status === 413 ? "Image exceeds the upload limit." : "Scan service unreachable. Try again later.");
      }
      const data = await res.json();
      if (currentFile !== submittedFile) return;
      if (data.success && data.analysis) {
        if (status) {
          status.style.color = "#16a34a";
          status.textContent = data.analysis.modelEngine?.startsWith("Google MedGemma (")
            ? "✓ Analysis complete using MedGemma"
            : "✓ Analysis complete";
        }
        renderResults(data.analysis);
      } else {
        throw new Error(data.message || data.error || "Analysis failed.");
      }
    } catch (err) {
      if (currentFile !== submittedFile) return;
      if (status) {
        status.style.color = "#dc2626";
        status.textContent = "✗ " + err.message;
      }
    } finally {
      if (btn && currentFile === submittedFile) {
        btn.disabled = false;
        btn.textContent = "🔬 Analyze scan";
      }
    }
  }

  function loadScanFile(file) {
    if (!file) return;
    currentFile = file;
    currentImg = null;
    document.getElementById("radResultsPanel").style.display = "none";
    document.getElementById("radViewerWrap").style.display = "none";
    document.getElementById("radUploadStatus").textContent = "";
    document.getElementById("radAnalyzeBtn").disabled = true;
    updateChatReport(null);

    const reader = new FileReader();
    reader.onload = (e) => {
      const img = new Image();
      img.onerror = () => {
        if (currentFile === file) document.getElementById("radUploadStatus").textContent = "Cannot open this file. Export a PNG, JPEG or WebP image.";
      };
      img.onload = () => {
        if (currentFile !== file) return;
        currentImg = img;
        const viewer = document.getElementById("radViewerWrap");
        if (viewer) viewer.style.display = "block";
        const btn = document.getElementById("radAnalyzeBtn");
        if (btn) btn.disabled = false;
        renderScanCanvas();
      };
      img.src = e.target.result;
    };
    reader.readAsDataURL(file);
  }

  function initRadiologySection() {
    const input = document.getElementById("radFileInput");
    const drop = document.getElementById("radDropZone");
    const analyzeBtn = document.getElementById("radAnalyzeBtn");

    if (!input || !drop) return;

    drop.addEventListener("click", () => input.click());
    drop.addEventListener("dragover", (e) => {
      e.preventDefault();
      drop.style.borderColor = "#0ea5e9";
    });
    drop.addEventListener("dragleave", () => {
      drop.style.borderColor = "var(--border, #cbd5e1)";
    });
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.style.borderColor = "var(--border, #cbd5e1)";
      if (e.dataTransfer.files[0]) loadScanFile(e.dataTransfer.files[0]);
    });
    input.addEventListener("change", (e) => {
      if (e.target.files[0]) loadScanFile(e.target.files[0]);
    });

    document.querySelectorAll(".rad-mod-pill").forEach((pill) => {
      pill.addEventListener("click", () => {
        selectedModality = pill.dataset.mod;
        document.querySelectorAll(".rad-mod-pill").forEach((p) => p.classList.remove("active"));
        pill.classList.add("active");
      });
    });

    if (analyzeBtn) analyzeBtn.addEventListener("click", runScanAnalysis);

    // Interactive viewer controls
    ["radBright", "radContrast"].forEach((id) => {
      document.getElementById(id)?.addEventListener("input", renderScanCanvas);
    });
    document.getElementById("radInvertBtn")?.addEventListener("click", (e) => {
      invertMode = !invertMode;
      e.currentTarget.classList.toggle("active", invertMode);
      renderScanCanvas();
    });
    document.getElementById("radHeatmapBtn")?.addEventListener("click", (e) => {
      showHeatmap = !showHeatmap;
      e.currentTarget.classList.toggle("active", showHeatmap);
      renderScanCanvas();
    });
    document.getElementById("radResetBtn")?.addEventListener("click", () => {
      const b = document.getElementById("radBright");
      const c = document.getElementById("radContrast");
      if (b) b.value = 100;
      if (c) c.value = 100;
      invertMode = false;
      showHeatmap = false;
      document.getElementById("radInvertBtn")?.classList.remove("active");
      document.getElementById("radHeatmapBtn")?.classList.remove("active");
      renderScanCanvas();
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initRadiologySection);
  } else {
    initRadiologySection();
  }
})();
