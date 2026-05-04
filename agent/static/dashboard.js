(function () {
  const apiKeyInput = document.getElementById("apiKey");
  const runtimeApiKeyInput = document.getElementById("runtimeApiKey");
  const formNotice = document.getElementById("formNotice");
  const runtimeNotice = document.getElementById("runtimeNotice");
  const calibrationNotice = document.getElementById("calibrationNotice");
  const printerConfigNotice = document.getElementById("printerConfigNotice");
  const jobsBody = document.getElementById("jobsBody");
  const queueBody = document.getElementById("queueBody");
  const primaryPrinterSelect = document.getElementById("primaryPrinter");
  const secondaryPrinterSelect = document.getElementById("secondaryPrinter");
  let latestPrinterList = [];

  apiKeyInput.value = localStorage.getItem("print_agent_api_key") || "";

  function headers() {
    const key = apiKeyInput.value.trim();
    const base = {"Content-Type": "application/json"};
    if (key) {
      base["X-API-Key"] = key;
    }
    return base;
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function statusClass(status) {
    return "status-pill status-" + escapeHtml(status || "info");
  }

  function shortJobId(jobId) {
    return jobId ? String(jobId).slice(0, 10) : "";
  }

  function formatTime(value) {
    if (!value) {
      return "-";
    }
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return value;
    }
    return date.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
  }

  function setNotice(el, type, text) {
    el.className = "notice" + (type ? " " + type : "");
    el.textContent = text || "";
  }

  function optionLabel(printer) {
    if (!printer) {
      return "";
    }
    const parts = [printer.name];
    if (printer.is_default) {
      parts.push("[Default]");
    }
    if (printer.port) {
      parts.push("- " + printer.port);
    }
    return parts.join(" ");
  }

  function renderPrinterSelectOptions(printers, selectedPrimary, selectedSecondary) {
    primaryPrinterSelect.innerHTML = printers
      .map((printer) => `<option value="${escapeHtml(printer.name)}">${escapeHtml(optionLabel(printer))}</option>`)
      .join("");

    secondaryPrinterSelect.innerHTML = ['<option value="">No fallback printer</option>']
      .concat(printers.map((printer) => `<option value="${escapeHtml(printer.name)}">${escapeHtml(optionLabel(printer))}</option>`))
      .join("");

    if (selectedPrimary) {
      primaryPrinterSelect.value = selectedPrimary;
    }
    if (!primaryPrinterSelect.value && printers.length) {
      primaryPrinterSelect.value = printers[0].name;
    }
    if (selectedSecondary) {
      secondaryPrinterSelect.value = selectedSecondary;
    }
    if (secondaryPrinterSelect.value === primaryPrinterSelect.value) {
      secondaryPrinterSelect.value = "";
    }
  }

  function renderServiceUrls(status) {
    const values = [
      `Local: http://localhost:${status.port}`,
      `Bind: http://${status.host}:${status.port}`
    ];
    document.getElementById("serviceUrls").innerHTML = values.map((item) => `<div>${escapeHtml(item)}</div>`).join("");
  }

  function renderLastRasterLayout(layout) {
    const el = document.getElementById("lastRasterLayout");
    if (!layout) {
      el.textContent = "No raster print yet.";
      return;
    }
    const lines = [
      `printer=${layout.printer_name || "-"}`,
      `printable_width_px=${layout.printable_width_px || "-"}`,
      `physical_width_px=${layout.physical_width_px || "-"}`,
      `physical_offset_x_px=${layout.physical_offset_x_px || "-"}`,
      `physical_right_margin_px=${layout.physical_right_margin_px || "-"}`,
      `side_margin_px=${layout.side_margin_px || "-"}`,
      `center_guard_margin_px=${layout.center_guard_margin_px || "-"}`,
      `centerable_width_px=${layout.centerable_width_px || "-"}`,
      `base_draw_x_px=${layout.base_draw_x_px || "-"}`,
      `min_draw_x_px=${layout.min_draw_x_px || "-"}`,
      `max_draw_x_px=${layout.max_draw_x_px || "-"}`,
      `image_width_px=${layout.image_width_px || "-"}`,
      `content_width_px=${layout.content_width_px || "-"}`,
      `draw_x_px=${layout.draw_x_px || "-"}`
    ];
    el.innerHTML = lines.map((line) => `<div>${escapeHtml(line)}</div>`).join("");
  }

  function updateRoutingStatus(status) {
    const failoverEnabled = status.failover_enabled === true;
    const primaryDegraded = status.primary_degraded === true;
    document.getElementById("routingState").textContent = primaryDegraded
      ? "Secondary active"
      : (failoverEnabled ? "Primary -> Secondary" : "Primary only");
    document.getElementById("failoverBadge").textContent = primaryDegraded
      ? "Primary Degraded"
      : (failoverEnabled ? "Fallback Ready" : "No Fallback");
    document.getElementById("failoverBadge").className = "status-pill" + (
      primaryDegraded ? " status-warning" : (failoverEnabled ? " status-success" : "")
    );

    const meta = [
      "Primary: " + (status.primary_printer_name || "-"),
      "Secondary: " + (status.secondary_printer_name || "-")
    ];
    if (status.primary_degraded_until) {
      meta.push("Primary retry: " + formatTime(status.primary_degraded_until));
    }
    if (status.primary_degraded_reason) {
      meta.push("Degraded: " + status.primary_degraded_reason);
    }
    if (status.primary_recovery_detail) {
      meta.push("Recovery: " + status.primary_recovery_detail);
    }
    if (status.last_failover_at) {
      meta.push("Last failover: " + formatTime(status.last_failover_at));
    }
    if (status.last_failover_reason) {
      meta.push("Reason: " + status.last_failover_reason);
    }
    document.getElementById("failoverMeta").textContent = meta.join(" | ");
  }

  function healthRow(label, value, state) {
    return `<div class="health-row is-${state}"><span>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`;
  }

  function deriveHealth(status, latestJobs) {
    const issues = [];
    const warnings = [];
    const failedLatest = (latestJobs || []).find((job) => ["failed", "uncertain"].includes(job.status));

    if (status.raw_text_supported === false) {
      issues.push("RAW text unavailable");
    }
    if (status.raster_print_supported === false) {
      issues.push("Raster PNG unavailable");
    }
    if (status.state_file_ok === false) {
      issues.push("State file error");
    }
    if (failedLatest) {
      issues.push(`${failedLatest.status} job detected`);
    }
    if (status.primary_degraded === true) {
      warnings.push("Primary degraded");
    }
    if (status.queue_backlog_warning === true) {
      warnings.push("Queue backlog");
    }
    if ((status.consecutive_failures || 0) > 0) {
      warnings.push(`${status.consecutive_failures} consecutive failure(s)`);
    }

    if (issues.length) {
      return {state: "action", title: "Action Needed", detail: issues.join(" | ")};
    }
    if (warnings.length) {
      return {state: "warning", title: "Warning", detail: warnings.join(" | ")};
    }
    return {state: "ready", title: "Ready to Print", detail: "Agent, queue, and printer path look healthy."};
  }

  function renderHealth(status, latestJobs) {
    const health = deriveHealth(status, latestJobs);
    const healthCard = document.getElementById("healthCard");
    healthCard.className = "health-card health-" + health.state;
    document.getElementById("healthTitle").textContent = health.title;
    document.getElementById("healthDetail").textContent = health.detail;
    document.getElementById("healthBadge").textContent = health.title;
    document.getElementById("healthBadge").className = "status-pill status-" + health.state;
    document.getElementById("primaryPrinterLabel").textContent = status.primary_printer_name || "-";
    document.getElementById("secondaryPrinterLabel").textContent = status.secondary_printer_name || "No fallback";
    document.getElementById("lastSuccessLabel").textContent = formatTime(status.last_success_at);
    document.getElementById("lastFailureLabel").textContent = formatTime(status.last_failure_at);

    const rawState = status.raw_text_supported === false ? "bad" : "ok";
    const rasterState = status.raster_print_supported === false ? "bad" : "ok";
    const stateFileState = status.state_file_ok === false ? "bad" : "ok";
    const primaryState = status.primary_degraded === true ? "warn" : "ok";
    const failureState = (status.consecutive_failures || 0) > 0 ? "warn" : "ok";

    document.getElementById("healthList").innerHTML = [
      healthRow("RAW Text", status.raw_text_supported === false ? status.raw_text_detail || "Unavailable" : "Available", rawState),
      healthRow("Raster PNG", status.raster_print_supported === false ? status.raster_print_detail || "Unavailable" : "Available", rasterState),
      healthRow("State File", status.state_file_ok === false ? status.state_file_error || "Error" : "Writable", stateFileState),
      healthRow("Primary Route", status.primary_degraded === true ? status.primary_recovery_detail || "Degraded" : "Normal", primaryState),
      healthRow("Failures", `${status.consecutive_failures || 0} consecutive`, failureState)
    ].join("");
  }

  function renderQueue(queuePayload) {
    const rows = queuePayload.queue || [];
    document.getElementById("queueUpdated").textContent = "Queue " + rows.length;
    if (!rows.length) {
      queueBody.innerHTML = '<div class="empty-state">No pending jobs.</div>';
      return;
    }
    queueBody.innerHTML = rows.map((job) => {
      const source = job.project_name || job.source || "-";
      const detailTitle = job.summary || "No summary";
      const format = job.print_format || "raw_text";
      return `
        <article class="queue-item">
          <div class="queue-item-head">
            <div>
              <div class="queue-title">${escapeHtml(detailTitle)}</div>
              <div class="queue-meta mono" title="${escapeHtml(job.job_id)}">${escapeHtml(shortJobId(job.job_id))} | ${escapeHtml(format)} | ${escapeHtml(source)}</div>
            </div>
            <span class="${statusClass(job.status)}">${escapeHtml(job.status)}</span>
          </div>
          <div class="queue-meta">Copies: ${escapeHtml(job.copies)} | Created: ${escapeHtml(formatTime(job.created_at))}</div>
        </article>
      `;
    }).join("");
  }

  function renderJobs(rows) {
    if (!rows.length) {
      jobsBody.innerHTML = '<tr><td colspan="6" class="muted">No jobs yet.</td></tr>';
      return;
    }

    jobsBody.innerHTML = rows.map((job) => {
      const source = job.project_name || job.source || "-";
      const detailTitle = job.summary || "No summary";
      const format = job.print_format || "raw_text";
      const path = job.used_fallback ? "Fallback used" : "Primary path";
      const verification = job.verification_state ? `${job.verification_state}: ${job.verification_detail || ""}` : path;
      const rowClass = ["failed", "uncertain", "printing"].includes(job.status) ? ` class="row-${escapeHtml(job.status)}"` : "";
      return `
        <tr${rowClass}>
          <td>${escapeHtml(formatTime(job.updated_at))}</td>
          <td>
            <div class="job-summary">${escapeHtml(detailTitle)}</div>
            <div class="job-meta mono" title="${escapeHtml(job.job_id)}">${escapeHtml(shortJobId(job.job_id))} | ${escapeHtml(format)}</div>
          </td>
          <td>${escapeHtml(source)}</td>
          <td>
            <div class="job-summary">${escapeHtml(job.target_printer || "-")}</div>
            <div class="job-meta">${escapeHtml(verification)}</div>
          </td>
          <td>${escapeHtml(job.copies)}</td>
          <td><span class="${statusClass(job.status)}">${escapeHtml(job.status)}</span></td>
        </tr>
      `;
    }).join("");
  }

  async function loadRuntimeConfig() {
    const resp = await fetch("/config/runtime", {headers: headers()});
    const payload = await resp.json();
    if (!resp.ok) {
      throw new Error(payload.error || "Failed to load runtime settings");
    }
    document.getElementById("bindHost").value = payload.host || "";
    document.getElementById("bindPort").value = payload.port || "";
    runtimeApiKeyInput.value = payload.api_key_value || "";
  }

  async function loadPrinters(selectedPrimary, selectedSecondary) {
    const resp = await fetch("/printers", {headers: headers()});
    const payload = await resp.json();
    if (!resp.ok) {
      throw new Error(payload.error || "Failed to load printers");
    }
    latestPrinterList = payload.printers || [];
    renderPrinterSelectOptions(
      latestPrinterList,
      selectedPrimary || payload.primary_printer_name,
      selectedSecondary || payload.secondary_printer_name
    );
  }

  async function loadCalibration() {
    const resp = await fetch("/config/calibration");
    const payload = await resp.json();
    if (!resp.ok) {
      throw new Error(payload.error || "Failed to load calibration");
    }
    document.getElementById("rasterShiftX").value = payload.raster_shift_x_mm;
    document.getElementById("rasterSideMargin").value = payload.raster_side_margin_mm;
    renderLastRasterLayout(payload.last_raster_layout);
  }

  async function refresh() {
    const statusResp = await fetch("/status");
    const status = await statusResp.json();
    if (!statusResp.ok) {
      throw new Error(status.error || "Failed to load status");
    }

    document.getElementById("queuedCount").textContent = status.jobs.queued;
    document.getElementById("printingCount").textContent = status.jobs.printing;
    document.getElementById("successCount").textContent = status.jobs.success;
    document.getElementById("failedCount").textContent = (status.jobs.failed || 0) + (status.jobs.uncertain || 0);
    document.getElementById("printerName").textContent = "Printer: " + status.printer_name;
    document.getElementById("agentState").textContent = status.ok ? "Online" : "Offline";
    document.getElementById("agentState").className = "status-pill " + (status.ok ? "status-success" : "status-failed");
    document.getElementById("lastUpdated").textContent = "Updated " + formatTime(status.timestamp);
    renderServiceUrls(status);
    updateRoutingStatus(status);

    if (!latestPrinterList.length) {
      await loadPrinters(status.primary_printer_name, status.secondary_printer_name);
    } else {
      renderPrinterSelectOptions(latestPrinterList, status.primary_printer_name, status.secondary_printer_name);
    }

    const queueResp = await fetch("/queue", {headers: headers()});
    if (queueResp.status === 401) {
      queueBody.innerHTML = '<div class="empty-state">API key required for live queue.</div>';
    } else {
      const queuePayload = await queueResp.json();
      renderQueue(queuePayload);
    }

    const jobsResp = await fetch("/jobs?limit=30", {headers: headers()});
    if (jobsResp.status === 401) {
      jobsBody.innerHTML = '<tr><td colspan="6" class="muted">API key required.</td></tr>';
      renderHealth(status, []);
      return;
    }
    const jobsPayload = await jobsResp.json();
    const rows = jobsPayload.jobs || [];
    renderJobs(rows);
    renderHealth(status, rows);
  }

  async function saveRuntimeConfig() {
    setNotice(runtimeNotice, "", "Saving runtime settings...");
    document.getElementById("saveRuntimeBtn").disabled = true;
    try {
      const resp = await fetch("/config/runtime", {
        method: "POST",
        headers: headers(),
        body: JSON.stringify({
          host: document.getElementById("bindHost").value.trim(),
          port: Number.parseInt(document.getElementById("bindPort").value, 10),
          api_key: runtimeApiKeyInput.value.trim()
        })
      });
      const payload = await resp.json();
      if (!resp.ok) {
        throw new Error(payload.error || "Failed to save runtime settings");
      }
      apiKeyInput.value = runtimeApiKeyInput.value.trim();
      localStorage.setItem("print_agent_api_key", apiKeyInput.value);
      let message = payload.message || "Runtime settings saved.";
      if (payload.restart_required) {
        message += " Restart the service to apply the new bind.";
      }
      setNotice(runtimeNotice, "ok", message);
      await refresh();
    } catch (error) {
      setNotice(runtimeNotice, "error", error.message);
    } finally {
      document.getElementById("saveRuntimeBtn").disabled = false;
    }
  }

  async function savePrinterConfig() {
    const primaryPrinter = primaryPrinterSelect.value.trim();
    const secondaryPrinter = secondaryPrinterSelect.value.trim();
    if (!primaryPrinter) {
      setNotice(printerConfigNotice, "error", "Primary printer is required.");
      return;
    }
    if (secondaryPrinter && secondaryPrinter === primaryPrinter) {
      setNotice(printerConfigNotice, "error", "Secondary printer must be different from primary.");
      return;
    }

    setNotice(printerConfigNotice, "", "Saving printer config...");
    document.getElementById("savePrinterConfigBtn").disabled = true;
    try {
      const resp = await fetch("/config/printers", {
        method: "POST",
        headers: headers(),
        body: JSON.stringify({
          primary_printer: primaryPrinter,
          secondary_printer: secondaryPrinter
        })
      });
      const payload = await resp.json();
      if (!resp.ok) {
        throw new Error(payload.error || "Failed to save printer config");
      }
      setNotice(printerConfigNotice, "ok", payload.message || "Printer config saved.");
      await loadPrinters(payload.primary_printer_name, payload.secondary_printer_name);
      await refresh();
    } catch (error) {
      setNotice(printerConfigNotice, "error", error.message);
    } finally {
      document.getElementById("savePrinterConfigBtn").disabled = false;
    }
  }

  async function saveCalibration() {
    setNotice(calibrationNotice, "", "Saving calibration...");
    document.getElementById("saveCalibrationBtn").disabled = true;
    try {
      const resp = await fetch("/config/calibration", {
        method: "POST",
        headers: headers(),
        body: JSON.stringify({
          raster_shift_x_mm: Number.parseFloat(document.getElementById("rasterShiftX").value),
          raster_side_margin_mm: Number.parseFloat(document.getElementById("rasterSideMargin").value)
        })
      });
      const payload = await resp.json();
      if (!resp.ok) {
        throw new Error(payload.error || "Failed to save calibration");
      }
      setNotice(calibrationNotice, "ok", "Calibration saved.");
      await loadCalibration();
    } catch (error) {
      setNotice(calibrationNotice, "error", error.message);
    } finally {
      document.getElementById("saveCalibrationBtn").disabled = false;
    }
  }

  async function submitPrint() {
    setNotice(formNotice, "", "Submitting job...");
    document.getElementById("printBtn").disabled = true;
    try {
      const copies = Number.parseInt(document.getElementById("copies").value, 10);
      const text = document.getElementById("text").value;
      const resp = await fetch("/print", {
        method: "POST",
        headers: headers(),
        body: JSON.stringify({
          format: "raw_text",
          text: text,
          copies: copies,
          project_name: document.getElementById("projectName").value.trim(),
          source: document.getElementById("sourceName").value.trim()
        })
      });
      const payload = await resp.json();
      if (!resp.ok) {
        throw new Error(payload.error || "Request failed");
      }
      setNotice(formNotice, "ok", "Queued job " + shortJobId(payload.job_id));
      await refresh();
    } catch (error) {
      setNotice(formNotice, "error", error.message);
    } finally {
      document.getElementById("printBtn").disabled = false;
    }
  }

  document.getElementById("saveKeyBtn").addEventListener("click", () => {
    localStorage.setItem("print_agent_api_key", apiKeyInput.value.trim());
    setNotice(formNotice, "ok", "API key saved in this browser.");
    refresh().catch(() => {});
  });
  document.getElementById("refreshBtn").addEventListener("click", () => refresh().catch(() => {}));
  document.getElementById("saveRuntimeBtn").addEventListener("click", saveRuntimeConfig);
  document.getElementById("refreshPrintersBtn").addEventListener("click", () => {
    loadPrinters(primaryPrinterSelect.value, secondaryPrinterSelect.value)
      .then(() => setNotice(printerConfigNotice, "ok", "Printer list refreshed."))
      .catch((error) => setNotice(printerConfigNotice, "error", error.message));
  });
  document.getElementById("savePrinterConfigBtn").addEventListener("click", savePrinterConfig);
  document.getElementById("saveCalibrationBtn").addEventListener("click", saveCalibration);
  document.getElementById("printBtn").addEventListener("click", submitPrint);
  document.getElementById("clearBtn").addEventListener("click", () => {
    document.getElementById("text").value = "";
    formNotice.textContent = "";
  });

  Promise.all([loadRuntimeConfig(), loadCalibration(), refresh()])
    .catch((error) => {
      document.getElementById("agentState").textContent = "Error";
      document.getElementById("agentState").className = "status-pill status-failed";
      document.getElementById("healthTitle").textContent = "Dashboard Error";
      document.getElementById("healthDetail").textContent = error.message;
      document.getElementById("healthCard").className = "health-card health-action";
      setNotice(formNotice, "error", error.message);
    });

  window.setInterval(() => refresh().catch(() => {}), 3000);
})();
