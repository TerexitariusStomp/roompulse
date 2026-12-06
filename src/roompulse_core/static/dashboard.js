    const state = {
      events: [],
      catalog: [],
      queue: [],
      summary: null,
      audit: null,
      emergency: null,
    };

    const percent = value => `${Math.round((value || 0) * 100)}%`;
    const esc = value => String(value ?? "").replace(/[&<>'"]/g, char => ({"&":"&amp;","<":"&lt;",">":"&gt;","'":"&#39;","\"":"&quot;"}[char]));

    function showError(message) {
      const banner = document.getElementById("error-banner");
      banner.textContent = message;
      banner.classList.add("visible");
    }

    function clearError() {
      const banner = document.getElementById("error-banner");
      banner.textContent = "";
      banner.classList.remove("visible");
    }

    let operatorToken = window.localStorage.getItem("roompulse.operatorToken") || "";

    async function fetchJSON(url, options = {}, retry = true) {
      const headers = {...(options.headers || {})};
      if (operatorToken) headers.Authorization = `Bearer ${operatorToken}`;
      const response = await fetch(url, {...options, headers});
      if (response.status === 401 && retry) {
        operatorToken = window.prompt("Operator token required for this RoomPulse node") || "";
        if (operatorToken) {
          window.localStorage.setItem("roompulse.operatorToken", operatorToken);
          return fetchJSON(url, options, false);
        }
      }
      if (response.status === 401) throw new Error("operator authentication required");
      if (!response.ok) throw new Error(`${url} returned ${response.status}`);
      return response.json();
    }

    function latestRoomState() {
      const row = state.events.find(item => item.event_json);
      if (!row) return null;
      try {
        const event = typeof row.event_json === "string" ? JSON.parse(row.event_json) : row.event_json;
        return { event, row };
      } catch { return null; }
    }

    function meter(label, value, tone = "") {
      return `<div class="meter"><label>${label}</label><div class="track"><div class="fill ${tone}" style="width:${percent(value)}"></div></div><output>${percent(value)}</output></div>`;
    }


    function renderEmergency() {
      const label = document.getElementById("emergency-label");
      const note = document.getElementById("emergency-note");
      const button = document.getElementById("emergency-toggle");
      const control = document.getElementById("emergency-control");
      const engaged = state.emergency?.engaged === true;
      control.classList.toggle("engaged", engaged);
      label.textContent = engaged ? "Emergency stop engaged" : "Emergency stop released";
      note.textContent = engaged
        ? "Playback and lighting control paths fail closed until an operator releases the interlock."
        : "Engage immediately to block guarded playback and lighting execution on this node.";
      button.textContent = engaged ? "Release emergency stop" : "Engage emergency stop";
      button.classList.toggle("release", engaged);
      button.disabled = state.emergency == null;
    }

    function renderRoom() {
      const target = document.getElementById("room-content");
      const latest = latestRoomState();
      if (!latest) {
        target.innerHTML = `<div class="empty"><strong>No room signal yet.</strong>Run a simulated control step to inspect the guarded decision path.</div>`;
        document.getElementById("room-updated").textContent = "no run yet";
        return;
      }
      const room = latest.event.room_state || {};
      const safetyTone = room.safety_risk >= .65 ? "risk" : room.safety_risk >= .4 ? "warn" : "";
      target.innerHTML = `
        <div class="state-classification">
          <div class="state-mark"><span>${percent(room.engagement_score)}</span></div>
          <div>
            <p class="state-name">${esc(room.classification || "unknown")}</p>
            <p class="state-detail">${esc(room.total_occupancy ?? 0)} people observed in aggregate · confidence ${percent(room.confidence)}</p>
          </div>
        </div>
        <div class="meters">
          ${meter("engagement", room.engagement_score)}
          ${meter("beat alignment", room.beat_alignment)}
          ${meter("coherence", room.phase_coherence)}
          ${meter("safety risk", room.safety_risk, safetyTone)}
        </div>`;
      document.getElementById("room-updated").textContent = `event ${latest.row.id}`;
    }

    function renderEvents() {
      const body = document.getElementById("events-body");
      document.getElementById("event-count").textContent = `${state.events.length} events`;
      if (!state.events.length) {
        body.innerHTML = `<div class="empty"><strong>No control events recorded.</strong>The timeline appears after the first simulation or operator-approved control step.</div>`;
        return;
      }
      body.innerHTML = `<ul class="timeline">${state.events.slice(0, 8).map(row => {
        let event = {};
        try { event = JSON.parse(row.event_json); } catch { event = row.event_json || {}; }
        const decision = event.decision || {};
        const playback = event.playback_result || {};
        const execution = playback.adapter?.includes("simulated") && playback.applied ? "simulated" : playback.applied ? "applied" : "guarded";
        return `<li>
          <div class="row"><span>${esc(decision.action || "control event")}</span><span class="${playback.applied ? "status-ok" : "status-warning"}">${execution}</span></div>
          <div class="meta">event ${esc(row.id)} · reward ${esc(row.reward ?? "pending")} · ${esc(decision.transition_timing || "no timing")}</div>
          <div class="meta">${esc(playback.detail || decision.rationale || "")}</div>
        </li>`;
      }).join("")}</ul>`;
    }

    function renderCatalog() {
      const body = document.getElementById("catalog-body");
      document.getElementById("catalog-count").textContent = `${state.catalog.length} artifacts`;
      if (!state.catalog.length && !state.queue.length) {
        body.innerHTML = `<div class="empty"><strong>No artifacts yet.</strong>Signed public artifacts appear here after publication or trusted ingest.</div>`;
        return;
      }
      const artifactItems = state.catalog.length
        ? `<ul class="artifact-list">${state.catalog.slice(0, 5).map(row => `<li>
        <div class="row"><span>${esc(row.artifact_type)}</span><span class="status-${esc(row.status)}">${esc(row.status)}</span></div>
        <div class="meta">${esc(row.artifact_id)}</div>
        <div class="meta">${esc(row.created_bucket)} · ${esc(row.license)}</div>
      </li>`).join("")}</ul>`
        : `<div class="empty"><strong>No validated artifacts yet.</strong>Queued or ingested artifacts can still be inspected below.</div>`;
      const artifacts = `<h3 class="group-title">Catalog</h3>${artifactItems}`;
      const queue = state.queue.length
        ? `<h3 class="group-title">Publication queue</h3><ul class="artifact-list">${state.queue.slice(0, 4).map(row => `<li>
            <div class="row"><span>${esc(row.artifact_id)}</span><span class="status-${esc(row.status)}">${esc(row.status)}</span></div>
            <div class="meta">queued ${esc(row.queued_at || "locally")}</div>
          </li>`).join("")}</ul>`
        : `<h3 class="group-title">Publication queue</h3><div class="empty"><strong>Queue is empty.</strong>Artifacts waiting for manual or torrent publication appear here.</div>`;
      body.innerHTML = artifacts + queue;
    }

    function renderAudit() {
      const target = document.getElementById("audit-integrity");
      const audit = state.audit;
      document.getElementById("audit-count").textContent = `${audit?.entry_count ?? 0} entries`;
      if (!audit) {
        target.innerHTML = `<strong>Not checked</strong><span class="meta">waiting for local audit log</span>`;
        return;
      }
      if (!audit.entry_count) {
        target.innerHTML = `<strong>No audit entries</strong><span class="meta">audit events appear after local actions</span>`;
        return;
      }
      const cls = audit.valid ? "status-ok" : "status-error";
      target.innerHTML = `<strong class="${cls}">${audit.valid ? "Chain verified" : "Chain broken"}</strong><span class="meta">${audit.entry_count} entries checked${audit.broken_seq ? ` · broken at ${audit.broken_seq}` : ""}</span>`;
    }

    function renderDecision(result) {
      const output = document.getElementById("decision-output");
      const decision = result.decision || {};
      const playback = result.playback_result || {};
      output.innerHTML = `<strong>${esc(decision.action || "decision")}</strong> · ${esc(decision.transition_timing || "no timing")}<br>${esc(decision.rationale || "")}<br>${esc(playback.detail || "")}`;
    }

    function renderStoredDecision() {
      const latest = latestRoomState();
      if (!latest) return;
      renderDecision(latest.event);
    }

    function renderAll() {
      renderRoom();
      renderEvents();
      renderCatalog();
      renderAudit();
      renderEmergency();
      renderStoredDecision();
    }

    async function refresh() {
      clearError();
      try {
        const [events, catalog, queue, audit, health, emergency] = await Promise.all([
          fetchJSON("/control-events?limit=12"),
          fetchJSON("/catalog?limit=12"),
          fetchJSON("/queue"),
          fetchJSON("/audit/verify"),
          fetchJSON("/health"),
          fetchJSON("/emergency-stop"),
        ]);
        state.events = events.results || [];
        state.catalog = catalog.results || [];
        state.queue = queue.results || [];
        state.audit = audit;
        state.emergency = emergency;
        document.getElementById("serverless-status").textContent = health.strict_serverless ? "strict-serverless local node" : "network posture needs review";
        renderAll();
      } catch (error) {
        showError(`The local operator API could not be read. ${error.message}`);
      }
    }

    async function runStep() {
      const button = document.getElementById("run-step");
      button.disabled = true;
      button.textContent = "Running simulation…";
      clearError();
      try {
        const result = await fetchJSON("/control-step", {
          method: "POST",
          headers: {"Content-Type": "application/json"},
          body: JSON.stringify({
            zones: [{zone_id:"floor", role:"dancefloor", occupancy:24, active_ratio:.58, motion_energy:.62, beat_alignment:.66, phase_coherence:.58, density:.28, turbulence:.1, camera_confidence:.88}],
            context: {track_section:"buildup"}
          })
        });
        renderDecision(result);
        await refresh();
      } catch (error) {
        showError(`The simulated control step did not run. ${error.message}`);
      } finally {
        button.disabled = false;
        button.textContent = "Run simulated control step";
      }
    }


    async function toggleEmergencyStop() {
      const button = document.getElementById("emergency-toggle");
      const releasing = state.emergency?.engaged === true;
      if (releasing && !window.confirm("Release the emergency stop and allow guarded control paths again?")) return;
      button.disabled = true;
      clearError();
      try {
        state.emergency = await fetchJSON(releasing ? "/emergency-stop/release" : "/emergency-stop/engage", {method: "POST"});
        renderEmergency();
        await refresh();
      } catch (error) {
        showError(`The emergency-stop interlock could not be changed. ${error.message}`);
      } finally {
        button.disabled = false;
      }
    }

    document.getElementById("run-step").addEventListener("click", runStep);
    document.getElementById("emergency-toggle").addEventListener("click", toggleEmergencyStop);
    refresh();
    window.setInterval(refresh, 10000);
