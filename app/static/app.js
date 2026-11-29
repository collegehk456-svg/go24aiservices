const state = {
  token: localStorage.getItem("go24_token") || "",
  user: null,
  authRole: "CITIZEN",
  authMode: "LOGIN",
  stream: null,
  autoScanTimer: null,
  lastCapturedBlob: null,
  lastCaptureSource: "LIVE_CAMERA",
  lastCapturedAt: null,
  gps: { lat: null, lon: null },
  selectedRating: 5,
  modalTrackingCode: "",
};

function esc(str) {
  if (str === null || str === undefined) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.add("show");
  setTimeout(() => el.classList.remove("show"), 3200);
}

async function apiFetch(url, options = {}) {
  const headers = { ...(options.headers || {}) };
  if (state.token) {
    headers["Authorization"] = `Bearer ${state.token}`;
  }
  const res = await fetch(url, { ...options, headers });
  if (res.status === 401 && state.token) {
    clearSession();
  }
  return res;
}

// Health & GPS
async function checkHealth() {
  const dbPill = document.getElementById("db-pill");
  const aiPill = document.getElementById("ai-pill");
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    dbPill.className = data.database?.connected ? "pill ok" : "pill err";
    dbPill.textContent = data.database?.connected ? "PostgreSQL: Connected" : "PostgreSQL: Offline";
    if (data.ai_model?.ready) {
      const acc = data.ai_model.val_accuracy ? ` (${Math.round(data.ai_model.val_accuracy * 100)}%)` : "";
      aiPill.className = "pill ok";
      aiPill.textContent = `AI Model: Ready${acc}`;
    } else {
      aiPill.className = "pill err";
      aiPill.textContent = "AI Model: Not Ready";
    }
  } catch {
    dbPill.className = "pill err";
    dbPill.textContent = "Server Offline";
  }
}

function requestGps() {
  const gpsPill = document.getElementById("gps-pill");
  if (!navigator.geolocation) {
    gpsPill.textContent = "GPS: unsupported";
    return;
  }
  gpsPill.textContent = "GPS: locating...";
  navigator.geolocation.getCurrentPosition(
    (pos) => {
      state.gps.lat = Number(pos.coords.latitude.toFixed(6));
      state.gps.lon = Number(pos.coords.longitude.toFixed(6));
      gpsPill.className = "pill ok";
      gpsPill.textContent = `GPS: ${state.gps.lat}, ${state.gps.lon}`;
    },
    () => {
      gpsPill.className = "pill";
      gpsPill.textContent = "GPS: optional";
    },
    { enableHighAccuracy: true, timeout: 6000 }
  );
}

// Auth UI Logic
function syncAuthFormUI() {
  document.getElementById("role-tab-citizen").classList.toggle("active", state.authRole === "CITIZEN");
  document.getElementById("role-tab-authority").classList.toggle("active", state.authRole === "AUTHORITY");
  document.getElementById("mode-tab-login").classList.toggle("active", state.authMode === "LOGIN");
  document.getElementById("mode-tab-register").classList.toggle("active", state.authMode === "REGISTER");

  const isReg = state.authMode === "REGISTER";
  document.getElementById("register-fields").classList.toggle("hidden", !isReg);
  document.getElementById("authority-register-fields").classList.toggle("hidden", !(isReg && state.authRole === "AUTHORITY"));
  document.getElementById("auth-name").required = isReg;
  document.getElementById("btn-auth-submit").textContent = isReg
    ? `Create ${state.authRole === "AUTHORITY" ? "Authority" : "Citizen"} Account`
    : `Sign In as ${state.authRole === "AUTHORITY" ? "Authority" : "Citizen"}`;
  document.getElementById("auth-error").innerHTML = "";
}

document.getElementById("role-tab-citizen").addEventListener("click", () => {
  state.authRole = "CITIZEN";
  syncAuthFormUI();
});
document.getElementById("role-tab-authority").addEventListener("click", () => {
  state.authRole = "AUTHORITY";
  syncAuthFormUI();
});
document.getElementById("mode-tab-login").addEventListener("click", () => {
  state.authMode = "LOGIN";
  syncAuthFormUI();
});
document.getElementById("mode-tab-register").addEventListener("click", () => {
  state.authMode = "REGISTER";
  syncAuthFormUI();
});

document.getElementById("demo-citizen-btn").addEventListener("click", () => {
  state.authRole = "CITIZEN";
  state.authMode = "LOGIN";
  syncAuthFormUI();
  document.getElementById("auth-email").value = "citizen@go24.gov.in";
  document.getElementById("auth-password").value = "Citizen@123";
  showToast("Filled Demo Citizen credentials — click Sign In");
});

document.getElementById("demo-roads-btn").addEventListener("click", () => {
  state.authRole = "AUTHORITY";
  state.authMode = "LOGIN";
  syncAuthFormUI();
  document.getElementById("auth-email").value = "rajesh.verma@go24.gov.in";
  document.getElementById("auth-password").value = "Officer@123";
  showToast("Filled Roads Officer credentials — click Sign In");
});

document.getElementById("demo-drainage-btn").addEventListener("click", () => {
  state.authRole = "AUTHORITY";
  state.authMode = "LOGIN";
  syncAuthFormUI();
  document.getElementById("auth-email").value = "arjun.reddy@go24.gov.in";
  document.getElementById("auth-password").value = "Officer@123";
  showToast("Filled Drainage Officer credentials — click Sign In");
});

document.getElementById("auth-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const errEl = document.getElementById("auth-error");
  errEl.innerHTML = "";

  const email = document.getElementById("auth-email").value.trim();
  const password = document.getElementById("auth-password").value;

  const isReg = state.authMode === "REGISTER";
  const endpoint = isReg ? "/api/auth/register" : "/api/auth/login";
  const payload = isReg
    ? {
        full_name: document.getElementById("auth-name").value.trim(),
        phone: document.getElementById("auth-phone").value.trim(),
        email,
        password,
        role: state.authRole,
        department_code: document.getElementById("auth-dept").value,
        zone: document.getElementById("auth-zone").value,
        designation: document.getElementById("auth-designation").value.trim() || "Department Officer",
      }
    : { email, password, role: state.authRole };

  const res = await fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) {
    errEl.innerHTML = `<div class="banner error">${esc(data.detail || "Authentication failed.")}</div>`;
    return;
  }

  state.token = data.token;
  state.user = data.user;
  localStorage.setItem("go24_token", state.token);
  enterAppView();
  showToast(`Welcome, ${state.user.full_name}`);
});

document.getElementById("btn-logout").addEventListener("click", async () => {
  await apiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  clearSession();
  showToast("Signed out");
});

function clearSession() {
  stopCamera();
  state.token = "";
  state.user = null;
  localStorage.removeItem("go24_token");
  document.getElementById("auth-view").classList.remove("hidden");
  document.getElementById("app-view").classList.add("hidden");
  document.getElementById("user-pill").classList.add("hidden");
  document.getElementById("btn-logout").classList.add("hidden");
}

async function restoreSession() {
  if (!state.token) return;
  try {
    const res = await apiFetch("/api/auth/me");
    if (!res.ok) {
      clearSession();
      return;
    }
    const data = await res.json();
    state.user = data.user;
    enterAppView();
  } catch {
    clearSession();
  }
}

function enterAppView() {
  document.getElementById("auth-view").classList.add("hidden");
  document.getElementById("app-view").classList.remove("hidden");

  const u = state.user;
  const userPill = document.getElementById("user-pill");
  userPill.classList.remove("hidden");
  userPill.textContent =
    u.role === "AUTHORITY"
      ? `Authority: ${u.full_name} (${u.department_code || "GOV"})`
      : `Citizen: ${u.full_name}`;
  document.getElementById("btn-logout").classList.remove("hidden");

  const nav = document.getElementById("app-nav");
  if (u.role === "AUTHORITY") {
    nav.innerHTML = `
      <button class="tab-btn active" data-panel="authority">Officer Command Center</button>
      <button class="tab-btn" data-panel="notifications">Notification Inbox</button>
      <button class="tab-btn" data-panel="track">Inspect Complaint</button>
    `;
    document.getElementById("authority-banner").innerHTML = `
      <h2 style="margin:0 0 4px;">Welcome, ${esc(u.full_name)}</h2>
      <div class="muted">${esc(u.officer_designation || "Authority Officer")} · <strong>${esc(u.department_name || "Municipal Authority")}</strong> · ${esc(u.officer_zone || "All Zones")}</div>
    `;
    bindNavTabs();
    switchPanel("authority");
  } else {
    nav.innerHTML = `
      <button class="tab-btn active" data-panel="report">Report an Issue</button>
      <button class="tab-btn" data-panel="my-complaints">My Complaints</button>
      <button class="tab-btn" data-panel="track">Track &amp; Feedback</button>
    `;
    bindNavTabs();
    switchPanel("report");
  }
}

function bindNavTabs() {
  document.querySelectorAll("#app-nav .tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchPanel(btn.dataset.panel));
  });
}

function switchPanel(panelName) {
  document.querySelectorAll("#app-nav .tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.panel === panelName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("hidden", p.id !== `panel-${panelName}`);
  });
  if (panelName === "my-complaints") loadMyComplaints();
  if (panelName === "authority") loadAuthorityDashboard();
  if (panelName === "notifications") loadNotificationsFeed();
}

// Report Mode Toggle (AI Camera vs Manual)
document.getElementById("pick-ai-mode").addEventListener("click", () => {
  document.getElementById("pick-ai-mode").classList.add("active");
  document.getElementById("pick-manual-mode").classList.remove("active");
  document.getElementById("subpanel-ai").classList.remove("hidden");
  document.getElementById("subpanel-manual").classList.add("hidden");
});

document.getElementById("pick-manual-mode").addEventListener("click", () => {
  stopCamera();
  document.getElementById("pick-manual-mode").classList.add("active");
  document.getElementById("pick-ai-mode").classList.remove("active");
  document.getElementById("subpanel-manual").classList.remove("hidden");
  document.getElementById("subpanel-ai").classList.add("hidden");
});

// Live Camera Logic
const videoEl = document.getElementById("live-video");
const previewImgEl = document.getElementById("preview-image");
const placeholderEl = document.getElementById("camera-placeholder");
const hudEl = document.getElementById("hud-overlay");
const canvasEl = document.getElementById("capture-canvas");

document.getElementById("btn-start-cam").addEventListener("click", startCamera);
document.getElementById("btn-stop-cam").addEventListener("click", stopCamera);
document.getElementById("btn-scan-once").addEventListener("click", analyzeCurrentView);
document.getElementById("btn-refresh-gps").addEventListener("click", requestGps);

async function startCamera() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
      audio: false,
    });
    state.stream = stream;
    state.lastCaptureSource = "LIVE_CAMERA";
    videoEl.srcObject = stream;
    videoEl.style.display = "block";
    previewImgEl.style.display = "none";
    placeholderEl.style.display = "none";
    hudEl.style.display = "flex";
    document.getElementById("btn-start-cam").classList.add("hidden");
    document.getElementById("btn-stop-cam").classList.remove("hidden");
    document.getElementById("btn-scan-once").disabled = false;
    document.getElementById("btn-submit-ai").disabled = false;
    requestGps();
    setupAutoScan();
  } catch (err) {
    showToast("Camera unavailable: " + err.message + " — use Upload Photo instead.");
  }
}

function stopCamera() {
  if (state.autoScanTimer) {
    clearInterval(state.autoScanTimer);
    state.autoScanTimer = null;
  }
  if (state.stream) {
    state.stream.getTracks().forEach((t) => t.stop());
    state.stream = null;
  }
  videoEl.style.display = "none";
  document.getElementById("btn-start-cam").classList.remove("hidden");
  document.getElementById("btn-stop-cam").classList.add("hidden");
}

function setupAutoScan() {
  if (state.autoScanTimer) clearInterval(state.autoScanTimer);
  if (document.getElementById("auto-scan-toggle").checked && state.stream) {
    state.autoScanTimer = setInterval(() => {
      if (state.stream) analyzeCurrentView();
    }, 1500);
  }
}
document.getElementById("auto-scan-toggle").addEventListener("change", setupAutoScan);

async function captureVideoFrameBlob() {
  const w = videoEl.videoWidth || 640;
  const h = videoEl.videoHeight || 480;
  canvasEl.width = w;
  canvasEl.height = h;
  canvasEl.getContext("2d").drawImage(videoEl, 0, 0, w, h);
  return new Promise((resolve) => canvasEl.toBlob(resolve, "image/jpeg", 0.9));
}

async function analyzeCurrentView() {
  let blob = null;
  if (state.stream) {
    blob = await captureVideoFrameBlob();
    state.lastCapturedBlob = blob;
    state.lastCaptureSource = "LIVE_CAMERA";
    state.lastCapturedAt = new Date().toISOString();
  } else if (state.lastCapturedBlob) {
    blob = state.lastCapturedBlob;
  }
  if (!blob) return;

  const form = new FormData();
  form.append("file", blob, "frame.jpg");
  form.append("zone", document.getElementById("ai-zone").value);

  const res = await apiFetch("/api/ai/analyze-frame", { method: "POST", body: form });
  if (!res.ok) return;
  const data = await res.json();
  renderAiDetection(data);
}

document.getElementById("ai-file-input").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  stopCamera();
  state.lastCapturedBlob = file;
  state.lastCaptureSource = "FILE_UPLOAD";
  state.lastCapturedAt = new Date().toISOString();

  previewImgEl.src = URL.createObjectURL(file);
  previewImgEl.style.display = "block";
  placeholderEl.style.display = "none";
  hudEl.style.display = "flex";
  document.getElementById("btn-scan-once").disabled = false;
  document.getElementById("btn-submit-ai").disabled = false;

  await analyzeCurrentView();
  await previewEvidenceCheck(file);
});

async function previewEvidenceCheck(blob) {
  const form = new FormData();
  form.append("file", blob, blob.name || "evidence.jpg");
  form.append("capture_source", state.lastCaptureSource);
  form.append("captured_at", state.lastCapturedAt || new Date().toISOString());
  if (state.gps.lat !== null) form.append("latitude", String(state.gps.lat));
  if (state.gps.lon !== null) form.append("longitude", String(state.gps.lon));

  const res = await apiFetch("/api/evidence/verify", { method: "POST", body: form });
  if (!res.ok) return;
  const ev = await res.json();
  document.getElementById("ai-evidence-preview").innerHTML = `
    <div>
      <span class="badge badge-${esc(ev.verification_status)}">${esc(ev.verification_status)}</span>
      <strong style="margin-left:8px;">Score: ${esc(ev.evidence_score)}/100</strong>
    </div>
    <ul class="notes-list">${(ev.verification_notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
  `;
}

function renderAiDetection(data) {
  document.getElementById("hud-issue").textContent = data.detected_label || data.detected_category;
  const sev = data.recommended_severity || "MEDIUM";
  const sevEl = document.getElementById("hud-severity");
  sevEl.className = `badge badge-${esc(sev)}`;
  sevEl.textContent = sev;
  document.getElementById("hud-conf").textContent = `${Math.round((data.confidence || 0) * 100)}% confidence`;

  document.getElementById("ai-prob-list").innerHTML = (data.all_predictions || [])
    .map((p) => {
      const pct = Math.round(p.probability * 100);
      return `
        <div class="prob-item">
          <span>${esc(p.label)}</span>
          <div class="prob-bar-wrap"><div class="prob-bar" style="width:${pct}%"></div></div>
          <span class="mono">${pct}%</span>
        </div>
      `;
    })
    .join("");

  const dept = data.department;
  const off = data.officer;
  document.getElementById("ai-routing-preview").innerHTML = dept
    ? `
      <div><strong>${esc(dept.name)}</strong> (${esc(dept.code)})</div>
      ${dept.sla_hours ? `<div class="muted">Target SLA: ${esc(dept.sla_hours)}h · Helpline: ${esc(dept.helpline || "")}</div>` : ""}
      ${off ? `<div style="margin-top:6px;"><strong>Officer:</strong> ${esc(off.name)} (${esc(off.designation)}) · ${esc(off.zone)}</div>` : ""}
    `
    : `<span class="muted">Pending</span>`;
}

// Submit AI Complaint
document.getElementById("btn-submit-ai").addEventListener("click", async () => {
  const btn = document.getElementById("btn-submit-ai");
  const resultEl = document.getElementById("ai-submit-result");
  btn.disabled = true;
  btn.textContent = "Verifying & Registering...";

  try {
    let blob = state.lastCapturedBlob;
    if (state.stream) {
      blob = await captureVideoFrameBlob();
      state.lastCapturedBlob = blob;
      state.lastCapturedAt = new Date().toISOString();
    }
    if (!blob) {
      resultEl.innerHTML = `<div class="banner error">Please capture a camera frame or upload a photo first.</div>`;
      return;
    }

    const form = new FormData();
    form.append("submission_mode", "AI_CAMERA");
    form.append("issue_category", "auto");
    form.append("zone", document.getElementById("ai-zone").value);
    form.append("address", document.getElementById("ai-address").value);
    form.append("description", document.getElementById("ai-description").value);
    form.append("capture_source", state.lastCaptureSource);
    form.append("captured_at", state.lastCapturedAt || new Date().toISOString());
    if (state.gps.lat !== null) form.append("latitude", String(state.gps.lat));
    if (state.gps.lon !== null) form.append("longitude", String(state.gps.lon));
    form.append("file", blob, blob.name || "live_capture.jpg");

    const res = await apiFetch("/api/complaints", { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) {
      resultEl.innerHTML = `<div class="banner error">${esc(data.detail || "Registration failed.")}</div>`;
      return;
    }

    if (data.evidence) {
      document.getElementById("ai-evidence-preview").innerHTML = `
        <div><span class="badge badge-${esc(data.evidence.verification_status)}">${esc(data.evidence.verification_status)}</span>
        <strong style="margin-left:8px;">Score: ${esc(data.complaint.evidence_score)}/100</strong></div>
        <ul class="notes-list">${(data.evidence.verification_notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
      `;
    }
    resultEl.innerHTML = renderCreatedBanner(data);
    showToast(`Complaint ${data.complaint.tracking_code} registered!`);
  } finally {
    btn.disabled = false;
    btn.textContent = "Capture, Verify & Register Complaint";
  }
});

// Submit Manual Complaint
document.getElementById("manual-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const resultEl = document.getElementById("manual-submit-result");
  const form = new FormData();
  form.append("submission_mode", "MANUAL");
  form.append("issue_category", document.getElementById("man-category").value);
  form.append("zone", document.getElementById("man-zone").value);
  form.append("title", document.getElementById("man-title").value);
  form.append("description", document.getElementById("man-description").value);
  form.append("address", document.getElementById("man-address").value);
  form.append("capture_source", "FILE_UPLOAD");
  form.append("captured_at", new Date().toISOString());
  if (state.gps.lat !== null) form.append("latitude", String(state.gps.lat));
  if (state.gps.lon !== null) form.append("longitude", String(state.gps.lon));

  const fileInput = document.getElementById("man-file");
  if (fileInput.files[0]) form.append("file", fileInput.files[0]);

  const res = await apiFetch("/api/complaints", { method: "POST", body: form });
  const data = await res.json();
  if (!res.ok) {
    resultEl.innerHTML = `<div class="banner error">${esc(data.detail || "Submission failed")}</div>`;
    return;
  }
  resultEl.innerHTML = renderCreatedBanner(data);
  showToast(`Complaint ${data.complaint.tracking_code} registered!`);
  e.target.reset();
});

function renderCreatedBanner(data) {
  const c = data.complaint;
  const dept = data.department;
  const off = data.officer;
  return `
    <div class="banner">
      <div><strong>Complaint Registered &amp; Officer Notified!</strong></div>
      <div style="margin-top:6px;">
        Tracking Code: <span class="mono" style="font-size:15px; font-weight:800;">${esc(c.tracking_code)}</span>
        · <span class="badge badge-${esc(c.status)}">${esc(c.status)}</span>
      </div>
      <div style="font-size:13px; margin-top:4px;">
        Issue: <strong>${esc(c.issue_category)}</strong> · Department: <strong>${esc(dept?.name || "Assigned")}</strong>
        ${off ? ` · Officer: <strong>${esc(off.name)}</strong>` : ""}
      </div>
      <div class="btn-row">
        <button class="btn btn-primary btn-sm" type="button" onclick="openTracking('${esc(c.tracking_code)}')">
          View Status &amp; Give Feedback
        </button>
      </div>
    </div>
  `;
}

// Citizen: My Complaints
document.getElementById("btn-refresh-mine").addEventListener("click", loadMyComplaints);

async function loadMyComplaints() {
  const container = document.getElementById("my-complaints-list");
  container.innerHTML = `<div class="muted">Loading your complaints...</div>`;
  const res = await apiFetch("/api/complaints?mine=true");
  if (!res.ok) return;
  const data = await res.json();
  if (!data.complaints.length) {
    container.innerHTML = `<div class="card"><div class="muted">You haven't filed any complaints yet. Switch to <strong>Report an Issue</strong> to submit one!</div></div>`;
    return;
  }
  container.innerHTML = data.complaints
    .map(
      (c) => `
      <div class="complaint-card">
        <div style="display:flex; justify-content:space-between; align-items:center;">
          <span class="mono" style="font-weight:700; color:var(--primary);">${esc(c.tracking_code)}</span>
          <span class="badge badge-${esc(c.status)}">${esc(c.status)}</span>
        </div>
        <div style="font-weight:700; font-size:15px;">${esc(c.title)}</div>
        <div class="muted">${esc(c.issue_category)} · <span class="badge badge-${esc(c.severity)}">${esc(c.severity)}</span> · ${esc(c.submission_mode)}</div>
        <div class="muted">Dept: ${esc(c.department_name || "-")} · Officer: ${esc(c.officer_name || "Pending")}</div>
        <div style="margin-top:auto; padding-top:8px; display:flex; justify-content:space-between; align-items:center;">
          <span class="muted" style="font-size:12px;">${new Date(c.created_at).toLocaleDateString()}</span>
          <button class="btn btn-primary btn-sm" type="button" onclick="openTracking('${esc(c.tracking_code)}')">View &amp; Rate</button>
        </div>
      </div>
    `
    )
    .join("");
}

// Public & Authenticated Tracking
document.getElementById("btn-public-track").addEventListener("click", async () => {
  const code = document.getElementById("public-track-input").value.trim();
  if (!code) return;
  await renderTrackingDetail(code, document.getElementById("public-track-result"), true);
});

document.getElementById("btn-track-search").addEventListener("click", () => {
  const code = document.getElementById("track-input").value.trim();
  if (code) openTracking(code);
});

window.openTracking = async function (code) {
  if (state.user) {
    document.getElementById("track-input").value = code;
    switchPanel("track");
    await renderTrackingDetail(code, document.getElementById("track-detail-container"), false);
  }
};

async function renderTrackingDetail(code, container, isPublicPreview) {
  container.innerHTML = `<div class="card"><div class="muted">Loading ${esc(code)}...</div></div>`;
  const res = await apiFetch(`/api/complaints/${encodeURIComponent(code)}`);
  const data = await res.json();
  if (!res.ok) {
    container.innerHTML = `<div class="banner error">${esc(data.detail || "Complaint not found.")}</div>`;
    return;
  }

  const c = data.complaint;
  const ev = data.evidence?.[0];
  const history = data.status_history || [];
  const notifs = data.notifications || [];
  const feedbacks = data.feedback || [];
  const steps = ["REGISTERED", "VERIFIED", "ASSIGNED", "IN_PROGRESS", "RESOLVED"];
  const reachedIdx = Math.max(
    steps.indexOf(c.status),
    history.reduce((acc, h) => Math.max(acc, steps.indexOf(h.to_status)), 0)
  );

  container.innerHTML = `
    <div class="card" style="margin-bottom:16px;">
      <div style="display:flex; justify-content:space-between; align-items:flex-start; flex-wrap:wrap; gap:10px;">
        <div>
          <div class="mono" style="color:var(--primary); font-weight:700;">${esc(c.tracking_code)}</div>
          <h2 style="margin:4px 0 2px;">${esc(c.title)}</h2>
          <div class="muted">${esc(c.description || "Submitted via GO 24 portal.")}</div>
        </div>
        <span class="badge badge-${esc(c.status)}">${esc(c.status)}</span>
      </div>
      <div class="stepper">
        ${steps.map((s, idx) => `<div class="step-node ${idx <= reachedIdx ? "done" : ""}">${s.replace("_", " ")}</div>`).join("")}
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <h3>Department, Officer &amp; Timeline</h3>
        <div class="info-box">
          <div><strong>Category:</strong> ${esc(c.issue_category)} · <span class="badge badge-${esc(c.severity)}">${esc(c.severity)}</span></div>
          <div style="margin-top:6px;"><strong>Department:</strong> ${esc(c.department_name || "Pending")} (SLA: ${esc(c.sla_hours || "-")}h)</div>
          <div style="margin-top:6px;"><strong>Assigned Officer:</strong> ${esc(c.officer_name || "Pending")} ${c.officer_designation ? `(${esc(c.officer_designation)})` : ""}</div>
          <div class="muted">${esc(c.officer_phone || "")} ${c.officer_email ? `· ${esc(c.officer_email)}` : ""} · ${esc(c.zone)}</div>
        </div>
        <div class="info-box">
          <h3>Status History</h3>
          <div class="timeline">
            ${history
              .map(
                (h) => `
                <div class="timeline-item">
                  <div><strong>${esc(h.to_status)}</strong> <span class="muted">by ${esc(h.changed_by)} · ${new Date(h.created_at).toLocaleString()}</span></div>
                  <div class="muted">${esc(h.remarks)}</div>
                </div>`
              )
              .join("")}
          </div>
        </div>
      </div>

      <div class="card">
        <h3>Evidence &amp; Feedback</h3>
        ${
          ev
            ? `<div class="info-box">
                <div style="display:flex; justify-content:space-between; align-items:center;">
                  <strong>AI Metadata Verification</strong>
                  <span class="badge badge-${esc(ev.verification_status)}">${esc(ev.verification_status)} (${esc(c.evidence_score)}/100)</span>
                </div>
                ${ev.file_path ? `<img src="${esc(ev.file_path)}" alt="Evidence" style="width:100%; max-height:210px; object-fit:cover; border-radius:8px; margin-top:10px;" />` : ""}
                <div class="mono muted" style="font-size:11px; margin-top:8px;">SHA-256: ${esc(ev.sha256_hash)}</div>
                <ul class="notes-list">${(ev.verification_notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
              </div>`
            : `<div class="info-box"><div class="muted">No media attached.</div></div>`
        }

        <div class="info-box">
          <h3>Officer Alerts (${notifs.length})</h3>
          ${
            notifs.length
              ? notifs.map((n) => `<div class="muted"><span class="badge badge-VERIFIED">${esc(n.channel)}</span> ${esc(n.recipient)} — ${esc(n.delivery_status)}</div>`).join("")
              : `<div class="muted">No alerts recorded.</div>`
          }
        </div>

        ${
          !isPublicPreview && state.user && state.user.role === "CITIZEN"
            ? `<div class="info-box">
                <h3>Rate &amp; Give Feedback</h3>
                <div class="stars" id="feedback-stars">
                  ${[1, 2, 3, 4, 5].map((s) => `<button type="button" class="star-btn ${s <= state.selectedRating ? "active" : ""}" onclick="setRating(${s})">★</button>`).join("")}
                </div>
                <div class="field" style="margin-top:8px;">
                  <textarea id="fb-comment" rows="2" placeholder="Share feedback on resolution quality..."></textarea>
                </div>
                <label class="muted" style="display:flex; align-items:center; gap:8px; margin-bottom:10px;">
                  <input id="fb-reopen" type="checkbox" /> Request reopen if unresolved
                </label>
                <button class="btn btn-primary btn-sm" type="button" onclick="submitFeedback('${esc(c.tracking_code)}')">Submit Feedback</button>
              </div>`
            : ""
        }

        ${
          feedbacks.length
            ? `<div class="info-box"><h3>Citizen Feedback</h3>${feedbacks.map((f) => `<div class="muted">${"★".repeat(f.rating)} (${f.rating}/5) — ${esc(f.comment)}</div>`).join("")}</div>`
            : ""
        }
      </div>
    </div>
  `;
}

window.setRating = function (r) {
  state.selectedRating = r;
  document.querySelectorAll("#feedback-stars .star-btn").forEach((el, idx) => el.classList.toggle("active", idx + 1 <= r));
};

window.submitFeedback = async function (code) {
  const comment = document.getElementById("fb-comment").value;
  const reopen = document.getElementById("fb-reopen").checked;
  const res = await apiFetch(`/api/complaints/${encodeURIComponent(code)}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rating: state.selectedRating, comment, reopen_requested: reopen }),
  });
  if (res.ok) {
    showToast("Thank you for your feedback!");
    openTracking(code);
  }
};

// Authority Dashboard
document.getElementById("btn-refresh-command").addEventListener("click", loadAuthorityDashboard);
document.getElementById("filter-assigned-me").addEventListener("change", loadComplaintsTable);
document.getElementById("filter-dept").addEventListener("change", loadComplaintsTable);
document.getElementById("filter-status").addEventListener("change", loadComplaintsTable);
document.getElementById("filter-notif-mine").addEventListener("change", loadNotificationsFeed);

async function loadAuthorityDashboard() {
  await Promise.all([loadAnalytics(), loadDepartmentsDropdown(), loadComplaintsTable()]);
}

async function loadAnalytics() {
  const res = await apiFetch("/api/analytics");
  if (!res.ok) return;
  const data = await res.json();
  const s = data.summary || {};
  document.getElementById("analytics-stats").innerHTML = `
    <div class="stat-card"><div class="stat-lbl">Total Complaints</div><div class="stat-val">${esc(s.total_complaints || 0)}</div></div>
    <div class="stat-card"><div class="stat-lbl">AI Camera Mode</div><div class="stat-val" style="color:var(--primary);">${esc(s.ai_camera_count || 0)}</div></div>
    <div class="stat-card"><div class="stat-lbl">Verified Evidence</div><div class="stat-val" style="color:var(--success);">${esc(s.verified_evidence_count || 0)}</div></div>
    <div class="stat-card"><div class="stat-lbl">Open Cases</div><div class="stat-val" style="color:var(--warning);">${esc(s.open_count || 0)}</div></div>
    <div class="stat-card"><div class="stat-lbl">Resolved</div><div class="stat-val" style="color:var(--success);">${esc(s.resolved_count || 0)}</div></div>
    <div class="stat-card"><div class="stat-lbl">Avg Rating</div><div class="stat-val" style="color:#d97706;">${s.avg_rating ? `${s.avg_rating} ★` : "—"}</div></div>
  `;
}

async function loadDepartmentsDropdown() {
  const select = document.getElementById("filter-dept");
  if (select.options.length > 1) return;
  const res = await apiFetch("/api/departments");
  if (!res.ok) return;
  const data = await res.json();
  (data.departments || []).forEach((d) => {
    const opt = document.createElement("option");
    opt.value = d.code;
    opt.textContent = `${d.name} (${d.code})`;
    select.appendChild(opt);
  });
}

async function loadComplaintsTable() {
  const assignedMe = document.getElementById("filter-assigned-me").checked;
  const dept = document.getElementById("filter-dept").value;
  const status = document.getElementById("filter-status").value;
  const params = new URLSearchParams();
  if (assignedMe) params.set("assigned_to_me", "true");
  if (dept) params.set("department_code", dept);
  if (status) params.set("status", status);

  const res = await apiFetch(`/api/complaints?${params.toString()}`);
  if (!res.ok) return;
  const data = await res.json();
  const tbody = document.getElementById("complaints-table-body");
  if (!data.complaints.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="muted">No complaints match this filter. Uncheck "Assigned to me only" to view all departments.</td></tr>`;
    return;
  }
  tbody.innerHTML = data.complaints
    .map(
      (c) => `
      <tr>
        <td>
          <a href="#" class="mono" style="color:var(--primary); font-weight:700;" onclick="openTracking('${esc(c.tracking_code)}'); return false;">${esc(c.tracking_code)}</a>
          <div class="muted">${esc(c.citizen_name)}</div>
          <div class="muted" style="font-size:11px;">${new Date(c.created_at).toLocaleString()}</div>
        </td>
        <td>
          <strong>${esc(c.issue_category)}</strong> <span class="badge badge-${esc(c.severity)}">${esc(c.severity)}</span>
          <div class="muted">${esc(c.submission_mode)}${c.evidence_status ? ` · ${esc(c.evidence_status)}` : ""}</div>
        </td>
        <td>
          <div>${esc(c.department_name || "-")}</div>
          <div class="muted">${esc(c.officer_name || "Unassigned")} (${esc(c.zone)})</div>
        </td>
        <td><span class="badge badge-${esc(c.status)}">${esc(c.status)}</span></td>
        <td>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button class="btn btn-sm" type="button" onclick="openTracking('${esc(c.tracking_code)}')">Inspect</button>
            <button class="btn btn-primary btn-sm" type="button" onclick="openStatusModal('${esc(c.tracking_code)}', '${esc(c.status)}')">Update</button>
          </div>
        </td>
      </tr>`
    )
    .join("");
}

// Modal for Officer Status Updates
window.openStatusModal = function (code, currentStatus) {
  state.modalTrackingCode = code;
  document.getElementById("modal-tracking-label").textContent = `${code} (Current: ${currentStatus})`;
  document.getElementById("modal-remarks").value = "";
  document.getElementById("status-modal").classList.add("open");
};

document.getElementById("modal-cancel").addEventListener("click", () => {
  document.getElementById("status-modal").classList.remove("open");
});

document.getElementById("modal-save").addEventListener("click", async () => {
  const newStatus = document.getElementById("modal-status-select").value;
  const remarks = document.getElementById("modal-remarks").value.trim() || `Status updated to ${newStatus}.`;
  const res = await apiFetch(`/api/complaints/${encodeURIComponent(state.modalTrackingCode)}/status`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status: newStatus, remarks }),
  });
  if (res.ok) {
    document.getElementById("status-modal").classList.remove("open");
    showToast(`${state.modalTrackingCode} updated to ${newStatus}`);
    loadAuthorityDashboard();
  }
});

async function loadNotificationsFeed() {
  const mine = document.getElementById("filter-notif-mine").checked;
  const res = await apiFetch(`/api/notifications?limit=25&mine=${mine ? "true" : "false"}`);
  if (!res.ok) return;
  const data = await res.json();
  const feed = document.getElementById("notifications-feed");
  if (!data.notifications.length) {
    feed.innerHTML = `<div class="muted">No notifications found.</div>`;
    return;
  }
  feed.innerHTML = data.notifications
    .map(
      (n) => `
      <div class="info-box" style="display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:10px;">
        <div>
          <div><span class="badge badge-ASSIGNED">${esc(n.channel)}</span> <strong>${esc(n.subject)}</strong></div>
          <div class="muted" style="margin-top:4px;">To: ${esc(n.officer_name)} (${esc(n.officer_designation)}) · ${new Date(n.sent_at).toLocaleString()}</div>
        </div>
        <button class="btn btn-sm" type="button" onclick="openTracking('${esc(n.tracking_code)}')">Open Case</button>
      </div>`
    )
    .join("");
}

checkHealth();
requestGps();
syncAuthFormUI();
restoreSession();
