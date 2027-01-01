'use strict';
(() => {
  const STAGES = [
    ['build', 'Build'],
    ['dev', 'AI Dev'],
    ['stable', 'AI Stable'],
    ['approval', 'Approval'],
    ['w10', '10%'],
    ['w50', '50%'],
    ['w100', '100%'],
  ];
  const STAGE_TITLES = {
    build: 'Build',
    dev: 'AI Dev',
    stable: 'AI Stable',
    approval: 'Approval',
    w10: '10% canary',
    w50: '50% rollout',
    w100: '100% rollout',
  };
  const MID = 70;
  const ROWS = [16, 43, 70, 97, 124];
  const NODE_X = [40, 120, 200, 280];
  const WAVE_COLS = { w10: [368], w50: [454, 486], w100: [552, 584, 616] };
  const HITS = [[0, 80], [80, 80], [160, 80], [240, 80], [320, 96], [416, 108], [524, 120]];
  const FONT = {
    0: '111101101101111', 1: '010110010010111', 2: '111001111100111',
    3: '111001111001111', 4: '101101111001001', 5: '111100111001111',
    6: '111100111101111', 7: '111001001001001', 8: '111101111101111',
    9: '111101111001111',
  };
  const SAMPLE_READINGS = ['112', '98', '124', '106', '141', '87', '119', '133', '104', '95', '128', '116', '109', '137', '101'];

  let dashReleases = [];
  let selectedReleaseKey = null;
  let selectedStage = null;
  let historyFilter = 'All';
  let releases = [];
  let devices = [];

  const byId = (id) => document.getElementById(id);
  const esc = (value) => String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
  const dot = (tone) => `<span class="rel-dot ${esc(tone || '')}"></span>`;

  function currentRelease() {
    if (!dashReleases.length) return null;
    return dashReleases.find((r) => (r.key || r.id) === selectedReleaseKey) || dashReleases[0];
  }

  function led(x, y) {
    return `M${x.toFixed(2)} ${y.toFixed(2)}h1.3v1.3h-1.3z`;
  }

  function digitsPath(text) {
    const pitch = 1.5;
    const width = text.length * 4 - 1;
    let path = '';
    [...text].forEach((ch, idx) => {
      const glyph = FONT[ch] || FONT['0'];
      [...glyph].forEach((on, p) => {
        if (on === '1') {
          path += led((idx * 4 + (p % 3) - width / 2) * pitch + 0.1, (Math.floor(p / 3) - 2.5) * pitch + 0.1);
        }
      });
    });
    return path;
  }

  function clockSvg(x, y, state, reading) {
    const lit = state === 'run' || state === 'done' || state === 'installing' || state === 'failed';
    let face = '';
    if (state === 'installing') {
      let on = '';
      let off = '';
      for (let i = 0; i < 12; i++) {
        for (let r = 0; r < 2; r++) {
          const px = led((i - 6) * 1.5 + 0.1, (r - 1) * 1.5 + 0.1);
          if (i < 7) on += px; else off += px;
        }
      }
      face = `<path d="${off}" fill="#4a5461"/><path d="${on}" fill="#eda100"/>`;
    } else if (lit) {
      face = `<path d="${digitsPath(reading)}" fill="#f4f6f8"/>`;
    } else {
      face = '<rect x="-11.5" y="-4" width="23" height="8" rx="1.2" fill="#e5eaf1"/>';
    }
    const mark = { run: '#159967', installing: '#eda100', failed: '#ab3636' }[state];
    return `<g transform="translate(${x} ${y})"><rect x="-14" y="-6.5" width="28" height="13" rx="2.5" fill="${lit ? '#1a1f26' : '#d5dde8'}"/>${face}${mark ? `<circle cx="13" cy="-6" r="3.75" fill="${mark}" stroke="#fff" stroke-width="1.5"/>` : ''}</g>`;
  }

  function nodeSvg(x, state) {
    if (state === 'ok') {
      return `<circle cx="${x}" cy="${MID}" r="9" fill="#159967"/><path d="M${x - 3.8} ${MID + 0.2}l2.7 2.7 5-5.4" fill="none" stroke="#fff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>`;
    }
    if (state === 'active') {
      return `<circle class="rel-node-pulse" cx="${x}" cy="${MID}" r="8"/><circle cx="${x}" cy="${MID}" r="8" fill="#fff" stroke="#eda100" stroke-width="2"/><circle cx="${x}" cy="${MID}" r="3.5" fill="#eda100"/>`;
    }
    if (state === 'danger') {
      return `<circle cx="${x}" cy="${MID}" r="9" fill="#ab3636"/><path d="M${x - 3} ${MID - 3}l6 6M${x + 3} ${MID - 3}l-6 6" stroke="#fff" stroke-width="1.8" stroke-linecap="round"/>`;
    }
    return `<circle cx="${x}" cy="${MID}" r="8" fill="#fff" stroke="#d5dde8" stroke-width="2"/>`;
  }

  function diagramSvg(rel) {
    const stageState = (key) => rel.stages[key]?.state || 'upcoming';
    const link = (d, kind) => (kind === 'active' ? `<path class="rel-link-rail" d="${d}"/>` : '') + `<path class="rel-link ${kind}" d="${d}"/>`;
    let lines = '';
    let marks = '';
    NODE_X.forEach((x, i) => {
      const kind = stageState(STAGES[i][0]);
      if (i) lines += link(`M${NODE_X[i - 1] + 9} ${MID}H${x - 9}`, kind);
      marks += nodeSvg(x, kind);
    });
    const clocks = rel.clocks || [];
    ROWS.forEach((y, i) => {
      const cState = clocks[i] || 'waiting';
      const w10State = stageState('w10');
      const w10Complete = w10State === 'ok' || w10State === 'advanced';
      let kind = w10State;
      if (kind === 'danger') kind = { run: 'ok', done: 'ok', failed: 'danger' }[cState] || 'upcoming';
      const end = w10State === 'danger' && cState === 'failed' ? 346 : 354;
      lines += link(`M289 ${MID}C321 ${MID} 315 ${y} 340 ${y}H${end}`, kind);
      if (w10State === 'danger' && cState === 'failed') {
        marks += `<path d="M346 ${y - 6}v12" stroke="#ab3636" stroke-width="2.5" stroke-linecap="round"/>`;
      }
      const w10Visual = w10Complete ? 'done' : (w10State === 'upcoming' || w10State === 'skipped' ? 'waiting' : cState);
      marks += clockSvg(WAVE_COLS.w10[0], y, w10Visual, SAMPLE_READINGS[i]);

      const s50 = stageState('w50');
      const s100 = stageState('w100');
      lines += link(`M382 ${y}H440`, s50) + link(`M468 ${y}H472`, s50);
      lines += link(`M500 ${y}H538`, s100) + link(`M566 ${y}H570`, s100) + link(`M598 ${y}H602`, s100);
      ['w50', 'w100'].forEach((key) => {
        const wState = stageState(key);
        WAVE_COLS[key].forEach((x, c) => {
          let cellState = 'waiting';
          if (wState === 'ok' || wState === 'advanced') cellState = 'done';
          else if (wState === 'active') cellState = c === 0 && cState === 'run' ? 'run' : 'installing';
          else if (wState === 'danger') cellState = i === 0 && c === 0 ? 'failed' : (cState === 'run' ? 'run' : 'waiting');
          marks += clockSvg(x, y, cellState, SAMPLE_READINGS[(i * 4 + c * 7 + (key === 'w50' ? 5 : 2)) % 15]);
        });
      });
    });
    const rank = (p) => (p.includes('rel-link-rail') ? 0 : p.includes('upcoming') ? 1 : p.includes('active') ? 3 : 2);
    const ordered = (lines.match(/<path[^>]*>/g) || []).sort((a, b) => rank(a) - rank(b)).join('');
    const cols = HITS.map(([x, w], i) => `<rect class="rel-col-bg" data-col="${STAGES[i][0]}" x="${x + 2}" y="2" width="${w - 4}" height="136" rx="9"/>`).join('');
    const hits = HITS.map(([x, w], i) => `<rect class="rel-hit" data-stage="${STAGES[i][0]}" x="${x}" y="0" width="${w}" height="140"/>`).join('');
    return `<svg viewBox="0 0 644 140" aria-hidden="true">${cols}${ordered}${marks}${hits}</svg>`;
  }

  function heartbeatMarkup(hb) {
    if (!hb) return '';
    const age = Math.max(0, Math.floor(Date.now() / 1000) - Number(hb.received_at || 0));
    const delayed = age >= 60;
    return `<span class="rel-heartbeat" data-hb-ts="${Number(hb.received_at || 0)}">${dot(delayed ? 'danger' : 'ok')}<span>Bench heartbeat · ${age}s ago${delayed ? ' · Delayed' : ''}</span></span>`;
  }

  function renderHistory() {
    const tbody = byId('rel-history-body');
    const empty = byId('rel-history-empty');
    if (!tbody) return;
    const query = (byId('rel-search')?.value || '').trim().toLowerCase().replace(/wi[\u2011-]?fi/g, 'wifi');
    const cur = currentRelease();
    const matches = dashReleases.filter((r) => {
      const group = r.tone === 'danger' ? 'Stopped' : r.tone === 'ok' ? 'Shipped' : 'Active';
      const notes = (r.stages?.build?.notes || []).join(' ');
      const haystack = `${r.id} ${r.change || ''} ${r.note || ''} ${notes}`.toLowerCase().replace(/wi[\u2011-]?fi/g, 'wifi');
      return (historyFilter === 'All' || group === historyFilter) && haystack.includes(query);
    });
    if (empty) empty.hidden = matches.length > 0;
    tbody.innerHTML = matches.map((r) => {
      const rKey = r.key || r.id;
      const manualPause = Boolean(r.paused && r.tone !== 'danger');
      return `
      <tr data-rel-key="${esc(rKey)}"${cur && rKey === (cur.key || cur.id) ? ' class="selected"' : ''}>
        <td><button type="button">${esc(r.id)}</button></td>
        <td class="rel-change">${esc(r.change)}</td>
        <td><span class="rel-state">${dot(manualPause ? '' : r.tone)}${esc(manualPause ? 'Paused' : r.status)}</span></td>
        <td class="quiet">${esc(r.result)}</td>
        <td class="quiet mono">${esc(r.built)}</td>
      </tr>`;
    }).join('');
  }

  function actionButtonsHtml(rel) {
    const parts = [];
    if (rel.can_start_canary) {
      parts.push('<button type="button" id="rel-approve-btn" aria-haspopup="dialog">Approve release</button>');
    } else if (rel.ready_to_approve) {
      parts.push('<button type="button" id="rel-approve-btn" aria-haspopup="dialog">Approve scorecard</button>');
    }
    if (rel.pausable && rel.active_rollout_id) {
      parts.push(`<button type="button" id="rel-pause-btn" class="${rel.expandable ? 'secondary' : ''}">${rel.paused ? 'Resume' : 'Pause'}</button>`);
    }
    if (rel.expandable && rel.active_rollout_id) {
      parts.push('<button type="button" id="rel-expand-btn" aria-haspopup="dialog">Expand…</button>');
    }
    return parts.join('');
  }

  function renderDashboard() {
    const shell = byId('rel-dashboard-content');
    const emptyState = byId('rel-dashboard-empty');
    const picker = byId('rel-picker');
    if (!shell) return;
    if (!dashReleases.length) {
      shell.hidden = true;
      if (emptyState) emptyState.hidden = false;
      if (picker) picker.innerHTML = '';
      return;
    }
    shell.hidden = false;
    if (emptyState) emptyState.hidden = true;

    const rel = currentRelease();
    selectedReleaseKey = rel.key || rel.id;
    if (!selectedStage || !rel.stages[selectedStage]) selectedStage = rel.open;

    if (picker) {
      picker.innerHTML = dashReleases.slice(0, 5).map((r) => {
        const rKey = r.key || r.id;
        const manualPause = Boolean(r.paused && r.tone !== 'danger');
        return `
        <button type="button" data-rel-key="${esc(rKey)}" aria-pressed="${rKey === selectedReleaseKey}">
          ${dot(manualPause ? '' : r.tone)}${esc(r.id)}
        </button>`;
      }).join('');
    }

    const alertEl = byId('rel-alert');
    if (alertEl) {
      alertEl.hidden = !rel.alert;
      alertEl.innerHTML = rel.alert ? `<strong>${esc(rel.alert.title)}.</strong> ${esc(rel.alert.message)}` : '';
    }

    const buttons = actionButtonsHtml(rel);
    const manualPause = Boolean(rel.paused && rel.tone !== 'danger');
    const readoutBody = manualPause
      ? '<span>Rollout paused</span>'
      : `<span class="rel-readout-time">${esc(rel.readout?.label || '')} <strong>${esc(rel.readout?.value || '')}</strong></span>`;
    byId('rel-summary').innerHTML = `
      <div class="rel-summary-main">
        <div class="rel-summary-title">
          <h2>${esc(rel.id)}</h2>
          <span class="rel-state">${dot(manualPause ? '' : rel.tone)}${esc(manualPause ? 'Paused' : rel.status)}</span>
        </div>
        <p>${esc(rel.note)}</p>
        ${heartbeatMarkup(rel.bench_heartbeat)}
      </div>
      <div class="rel-readout${buttons ? ' has-action' : ''}">
        ${readoutBody}
        ${buttons ? `<div class="rel-actions">${buttons}</div>` : ''}
      </div>`;

    const releaseCard = byId('rel-release-card');
    if (releaseCard) releaseCard.classList.toggle('is-paused', Boolean(rel.paused));

    const diagramEl = byId('rel-diagram');
    const stageSig = STAGES.map(([k]) => rel.stages[k]?.state || '').join(',');
    const diagramKey = `${selectedReleaseKey}:${stageSig}:${rel.paused}:${rel.active_percentage}:${(rel.clocks || []).join(',')}`;
    if (diagramEl && diagramEl.dataset.key !== diagramKey) {
      diagramEl.dataset.key = diagramKey;
      diagramEl.innerHTML = diagramSvg(rel);
    }

    byId('rel-stages').innerHTML = STAGES.map(([key, name]) => {
      const info = rel.stages[key];
      return `<button type="button" class="${esc(info.state)}" data-stage="${esc(key)}" aria-pressed="${key === selectedStage}">
        <b>${esc(name)}</b><small>${esc(info.label)}</small>
      </button>`;
    }).join('');

    const st = rel.stages[selectedStage];
    const held = rel.paused && st.state === 'active';
    const comparison = selectedStage === 'stable' ? rel.comparison : null;
    const baselineHtml = comparison ? `<span class="rel-baseline">vs ${esc(comparison.baseline_id)}</span>` : '';
    const subHtml = st.sub ? `<p class="rel-report-sub">${esc(st.sub)}</p>` : '';
    const hbHtml = selectedStage === 'stable' && rel.bench_heartbeat ? heartbeatMarkup(rel.bench_heartbeat) : '';
    const kpisHtml = (st.kpis || []).length
      ? `<dl class="rel-kpis">${st.kpis.map((item) => {
          const delta = comparison && item.metric ? comparison.deltas?.[item.metric] : null;
          const deltaHtml = delta ? `<small class="rel-delta ${esc(delta.direction)}">${esc(delta.text)}</small>` : '';
          return `<div><dt>${esc(item.label)}</dt><dd>${esc(item.value)}${deltaHtml}</dd></div>`;
        }).join('')}</dl>`
      : '';
    const rowsHtml = (st.rows || []).length
      ? `<ul class="rel-checks">${st.rows.map((row) => `<li>${dot(row.tone || 'ok')}<span>${esc(row.name)}</span><span class="mono">${esc(row.value)}</span></li>`).join('')}</ul>`
      : '';
    const notesHtml = (st.notes || []).length
      ? `<ul class="rel-notes">${st.notes.map((n) => `<li>${esc(n)}</li>`).join('')}</ul>`
      : '';

    byId('rel-report').innerHTML = `
      <div class="rel-report-heading">
        <h2>${esc(STAGE_TITLES[selectedStage] || selectedStage)}${baselineHtml}</h2>
        <span class="rel-state">${dot(held ? '' : st.state)}${esc(held ? 'Paused' : st.status)}</span>
      </div>${subHtml}${hbHtml}${kpisHtml}${rowsHtml}${notesHtml}`;

    renderHistory();
  }

  function showActionMessage(text, isError = false) {
    const el = byId('rel-action-msg');
    if (!el) return;
    el.textContent = text;
    el.hidden = !text;
    el.classList.toggle('is-error', Boolean(isError));
  }

  let pendingDashboardPayload = null;

  function openConfirmDialog(mode) {
    const rel = currentRelease();
    const dialog = byId('rel-confirm');
    if (!rel || !dialog) return;
    // Snapshot exact release, binary hash, rollout ID, and confirmed action at open time
    // so an in-flight background refresh can never change what the user is confirming.
    dialog.dataset.mode = mode;
    dialog.dataset.releaseId = String(rel.release_id || '');
    dialog.dataset.releaseLabel = String(rel.id || '');
    dialog.dataset.firmwareSha256 = String(rel.firmware_sha256 || '');
    dialog.dataset.startCanary = rel.can_start_canary ? 'true' : 'false';
    dialog.dataset.rolloutId = String(rel.active_rollout_id || '');
    const title = byId('rel-dialog-title');
    const body = byId('rel-dialog-body');
    const options = byId('rel-dialog-options');
    const submit = byId('rel-dialog-submit');

    if (mode === 'approve') {
      title.textContent = `Approve ${rel.id}?`;
      body.textContent = rel.can_start_canary
        ? `Start the 10% canary on ${rel.est_counts?.w10 || 0} clocks and watch them for 2 days before expanding.`
        : 'Record your scorecard approval for this exact tested firmware binary.';
      options.innerHTML = ['build', 'dev', 'stable'].map((k) => {
        const st = rel.stages[k];
        return `<div class="rel-choice">${dot(st.state)}${esc(STAGE_TITLES[k])}<small>${esc(st.status)}</small></div>`;
      }).join('');
      submit.textContent = rel.can_start_canary ? 'Approve & start 10% canary' : 'Approve scorecard';
    } else {
      const pct = rel.active_percentage || 10;
      const inCanary = pct < 50;
      const activeWaveKey = pct <= 25 ? 'w10' : (pct <= 75 ? 'w50' : 'w100');
      const remS = Number(rel.stages?.[activeWaveKey]?.remaining_s || 0);
      const cohort = rel.cohort_count || 0;
      const curTargeted = Math.ceil((cohort * pct) / 100);
      const add50 = Math.max(0, Math.ceil((cohort * 50) / 100) - curTargeted);
      const add100 = Math.max(0, cohort - curTargeted);
      title.textContent = remS > 0 ? `Expand ${rel.id} early?` : `Expand ${rel.id}?`;
      body.innerHTML = remS > 0 && rel.readout?.value
        ? `<strong>${esc(rel.readout.value)}</strong> remaining in the current watch window. Expanding now overrides the wait.`
        : 'Current watch window is complete. Choose the next customer wave percentage.';
      if (inCanary) {
        options.innerHTML = `
          <label class="rel-choice"><input type="radio" name="target_pct" value="50" checked>Accelerate to 50% <small>+${add50} clocks</small></label>
          <label class="rel-choice"><input type="radio" name="target_pct" value="100">Jump to 100% <small>+${add100} clocks</small></label>`;
        submit.textContent = 'Expand to 50%';
      } else {
        options.innerHTML = `<div class="rel-choice"><input type="hidden" name="target_pct" value="100">Accelerate to 100% <small>+${add100} clocks</small></div>`;
        submit.textContent = 'Expand to 100%';
      }
    }
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
  }

  function applyPendingDashboard() {
    if (pendingDashboardPayload !== null) {
      dashReleases = pendingDashboardPayload;
      pendingDashboardPayload = null;
      renderDashboard();
    }
  }

  async function loadDashboard() {
    try {
      const data = await fleet.request('/admin/api/releases/dashboard', undefined, 'GET');
      const nextReleases = data.releases || [];
      const dialog = byId('rel-confirm');
      if (dialog && dialog.open) {
        pendingDashboardPayload = nextReleases;
        return;
      }
      pendingDashboardPayload = null;
      dashReleases = nextReleases;
      renderDashboard();
    } catch (error) {
      showActionMessage(error.message, true);
    }
  }

  function setHover(key) {
    document.querySelectorAll('.rel-col-bg').forEach((el) => el.classList.toggle('is-hover', el.dataset.col === key));
    document.querySelectorAll('#rel-stages button').forEach((el) => el.classList.toggle('is-hover', el.dataset.stage === key));
  }

  const dashRoot = byId('release-dashboard');
  if (dashRoot) {
    dashRoot.addEventListener('mouseover', (event) => {
      const el = event.target.closest('[data-stage]');
      setHover(el ? el.dataset.stage : null);
    });
    dashRoot.addEventListener('mouseleave', () => setHover(null));
    dashRoot.addEventListener('click', async (event) => {
      const target = event.target.closest('[data-rel-key], [data-stage], #rel-pause-btn, #rel-expand-btn, #rel-approve-btn');
      if (!target) return;
      const rel = currentRelease();
      if (target.id === 'rel-approve-btn') {
        openConfirmDialog('approve');
        return;
      }
      if (target.id === 'rel-expand-btn') {
        openConfirmDialog('expand');
        return;
      }
      if (target.id === 'rel-pause-btn' && rel && rel.active_rollout_id) {
        target.disabled = true;
        showActionMessage('Saving…');
        try {
          await fleet.request(`/admin/api/rollouts/${rel.active_rollout_id}`, { paused: !rel.paused }, 'PATCH');
          showActionMessage(rel.paused ? 'Rollout resumed.' : 'Rollout paused.');
          await Promise.all([loadDashboard(), loadRollouts()]);
        } catch (error) {
          showActionMessage(error.message, true);
        } finally {
          target.disabled = false;
        }
        return;
      }
      if (target.dataset.stage) {
        selectedStage = target.dataset.stage;
        renderDashboard();
        return;
      }
      if (target.dataset.relKey) {
        selectedReleaseKey = target.dataset.relKey;
        const next = currentRelease();
        selectedStage = next ? next.open : 'build';
        showActionMessage('');
        renderDashboard();
        if (target.tagName === 'TR') {
          byId('release-dashboard')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      }
    });
  }

  const searchInput = byId('rel-search');
  if (searchInput) searchInput.addEventListener('input', renderHistory);

  const filterBar = byId('rel-filters');
  if (filterBar) {
    filterBar.addEventListener('click', (event) => {
      const btn = event.target.closest('button');
      if (!btn) return;
      historyFilter = btn.dataset.filter || 'All';
      [...filterBar.children].forEach((b) => b.setAttribute('aria-pressed', String(b === btn)));
      renderHistory();
    });
  }

  const confirmDialog = byId('rel-confirm');
  if (confirmDialog) {
    byId('rel-dialog-options')?.addEventListener('change', (event) => {
      if (event.target.name === 'target_pct') {
        byId('rel-dialog-submit').textContent = `Expand to ${event.target.value}%`;
      }
    });
    byId('rel-dialog-cancel')?.addEventListener('click', () => {
      confirmDialog.close();
      applyPendingDashboard();
    });
    confirmDialog.addEventListener('cancel', () => {
      setTimeout(applyPendingDashboard, 0);
    });
    confirmDialog.querySelector('form')?.addEventListener('submit', async (event) => {
      event.preventDefault();
      const mode = confirmDialog.dataset.mode;
      const releaseId = Number(confirmDialog.dataset.releaseId || 0);
      const releaseLabel = confirmDialog.dataset.releaseLabel || 'Release';
      const firmwareSha256 = confirmDialog.dataset.firmwareSha256 || '';
      const startCanary = confirmDialog.dataset.startCanary === 'true';
      const rolloutId = Number(confirmDialog.dataset.rolloutId || 0);
      const submitBtn = byId('rel-dialog-submit');
      submitBtn.disabled = true;
      try {
        if (mode === 'approve' && releaseId > 0) {
          await fleet.request(`/admin/api/releases/${releaseId}/approve`, {
            firmware_sha256: firmwareSha256,
            start_canary: startCanary,
          });
          showActionMessage(startCanary ? `${releaseLabel} approved and 10% canary started.` : `${releaseLabel} scorecard approved.`);
        } else if (rolloutId > 0) {
          const pctField = event.target.elements.target_pct;
          const pct = Number(pctField ? pctField.value : 100);
          await fleet.request(`/admin/api/rollouts/${rolloutId}`, { percentage: pct }, 'PATCH');
          showActionMessage(`${releaseLabel} expanded to ${pct}%.`);
        }
        pendingDashboardPayload = null;
        confirmDialog.close();
        await Promise.all([loadDashboard(), loadRollouts()]);
      } catch (error) {
        showActionMessage(error.message, true);
        confirmDialog.close();
        applyPendingDashboard();
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  // Frame-driven yellow dot-flow and active stage pulse (works across Safari/WebKit horizontal SVG paths).
  let animPhase = 0;
  let lastFrame = typeof performance !== 'undefined' ? performance.now() : Date.now();
  function tickPipeline(now) {
    const dt = Math.min(0.05, Math.max(0, (now - lastFrame) / 1000));
    lastFrame = now;
    const rel = currentRelease();
    if (rel && !rel.paused) {
      animPhase += dt;
      const offset = (11 - ((animPhase * 18) % 11)).toFixed(2);
      document.querySelectorAll('#rel-diagram .rel-link.active').forEach((el) => {
        el.setAttribute('stroke-dashoffset', offset);
      });
      const pulseT = (animPhase % 1.6) / 1.6;
      const r = (8 + pulseT * 7).toFixed(2);
      const op = ((1 - pulseT) * 0.75).toFixed(2);
      document.querySelectorAll('#rel-diagram .rel-node-pulse').forEach((el) => {
        el.setAttribute('r', r);
        el.setAttribute('stroke-opacity', op);
      });
    }
    if (typeof requestAnimationFrame === 'function') requestAnimationFrame(tickPipeline);
  }
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(tickPipeline);

  // Keep live bench heartbeat seconds ticking smoothly and poll read-only dashboard every 30s while visible.
  setInterval(() => {
    const nowSec = Math.floor(Date.now() / 1000);
    document.querySelectorAll('.rel-heartbeat[data-hb-ts]').forEach((el) => {
      const age = Math.max(0, nowSec - Number(el.dataset.hbTs || 0));
      const delayed = age >= 60;
      if (el.firstElementChild) el.firstElementChild.className = delayed ? 'rel-dot danger' : 'rel-dot ok';
      if (el.lastElementChild) el.lastElementChild.textContent = `Bench heartbeat · ${age}s ago${delayed ? ' · Delayed' : ''}`;
    });
  }, 1000);

  let pollInFlight = false;
  setInterval(async () => {
    if (pollInFlight || (typeof document !== 'undefined' && document.visibilityState === 'hidden')) return;
    const dialog = byId('rel-confirm');
    if (dialog && dialog.open) return;
    pollInFlight = true;
    try {
      await loadDashboard();
    } finally {
      pollInFlight = false;
    }
  }, 30000);

  // --- Existing manual deployment tools & signed manifests table ---
  const kind = document.querySelector('#deployment-kind');
  const releaseSelect = document.querySelector('#release-id');
  const candidateList = document.querySelector('#candidate-clocks');

  function updateCount() {
    if (!candidateList) return;
    I18n.text(document.querySelector('#selected-count'), I18n.message('{0} clocks selected', [candidateList.querySelectorAll('input:checked').length]));
  }
  function compareVersions(a, b) {
    const left = a.split('.').map(Number);
    const right = b.split('.').map(Number);
    for (let i = 0; i < 3; i++) {
      if (left[i] !== right[i]) return left[i] - right[i];
    }
    return 0;
  }
  function filterCandidates() {
    if (!candidateList) return;
    const query = (document.querySelector('#candidate-search')?.value || '').trim().toLowerCase();
    candidateList.querySelectorAll('[data-search]').forEach((row) => {
      row.hidden = !row.dataset.search.includes(query);
    });
  }
  function fillCandidates() {
    if (!candidateList || !releaseSelect) return;
    const selected = new Set([...candidateList.querySelectorAll('input:checked')].map((input) => input.value));
    const rel = releases.find((item) => String(item.id) === releaseSelect.value);
    candidateList.replaceChildren();
    const eligible = devices.filter((device) => device.rollout_capable && !device.blocked_at && device.connectivity !== 'retired' && (!rel?.hardware || device.hardware === rel.hardware) && (!rel || compareVersions(rel.version, device.firmware_version) > 0) && (!rel?.minimum_ota_version || compareVersions(device.firmware_version, rel.minimum_ota_version) >= 0));
    for (const device of eligible) {
      const label = fleet.element('label', null, 'choice');
      label.dataset.search = `${device.friendly_name} ${device.installation_id}`.toLowerCase();
      const checkbox = fleet.element('input');
      checkbox.type = 'checkbox';
      checkbox.value = device.installation_id;
      checkbox.checked = selected.has(device.installation_id);
      checkbox.addEventListener('change', updateCount);
      const text = fleet.element('span', device.friendly_name || device.installation_id.slice(0, 8));
      text.append(fleet.element('small', device.friendly_name ? `${device.installation_id.slice(0, 8)} · v${device.firmware_version} · ${device.connectivity}` : `v${device.firmware_version} · ${device.connectivity}`));
      label.append(checkbox, text);
      candidateList.append(label);
    }
    if (!eligible.length) candidateList.append(fleet.element('p', I18n.message('No eligible test clocks yet. Connect a clock running fleet-aware firmware.'), 'hint'));
    filterCandidates();
    updateCount();
  }
  function fillReleases() {
    if (!releaseSelect || !kind) return;
    const previous = releaseSelect.value;
    releaseSelect.replaceChildren();
    const available = releases.filter((item) => kind.value === 'candidate' || item.channel === 'stable');
    releaseSelect.append(new Option(available.length ? 'Choose a release' : 'No matching releases — synchronize GitHub', ''));
    for (const item of available) {
      const option = new Option(`v${item.version} · ${item.channel}${item.metadata_complete === false ? ' · synchronize required' : ''}`, item.id);
      option.disabled = item.metadata_complete === false;
      releaseSelect.append(option);
    }
    if (available.some((item) => String(item.id) === previous)) releaseSelect.value = previous;
    const tbody = document.querySelector('#releases-tbody');
    if (tbody) {
      tbody.replaceChildren();
      if (!releases.length) {
        const tr = fleet.element('tr');
        const td = fleet.element('td', I18n.message('No signed manifests imported. Synchronize GitHub to load releases.'), 'empty');
        td.colSpan = 4;
        tr.append(td);
        tbody.append(tr);
      } else {
        for (const item of releases) {
          const tr = fleet.element('tr');
          const link = fleet.element('a', I18n.message('Signed manifest'));
          link.href = item.manifest_url;
          link.rel = 'noreferrer';
          const td = fleet.element('td');
          td.append(link);
          tr.append(fleet.element('td', item.version), fleet.element('td', item.channel), fleet.element('td', item.published_at), td);
          tbody.append(tr);
        }
      }
    }
    fillCandidates();
  }

  function renderRollout(rollout) {
    const card = fleet.element('section', null, 'card rollout');
    const heading = fleet.element('div', null, 'heading');
    const title = fleet.element('div');
    title.append(
      fleet.element('h2', `v${rollout.version || rollout.release_version} · ${fleet.label(rollout.kind)}`),
      fleet.element('p', I18n.message('Started {0} · {1} targeted / {2} in initial group', [fleet.date(rollout.created_at), rollout.target_count, rollout.cohort_count]), 'hint'),
    );
    heading.append(title, fleet.element('span', rollout.ended_at ? I18n.message('Returned to stable') : rollout.paused ? I18n.message('Paused') : rollout.kind === 'stable' ? I18n.message('{0}% rollout', [rollout.percentage]) : I18n.message('Selected clocks'), 'pill'));
    card.append(heading);
    const counts = fleet.element('div', null, 'counts');
    for (const [status, count] of Object.entries(rollout.outcomes || {})) {
      counts.append(fleet.element('span', `${count} ${fleet.label(status)}`));
    }
    card.append(counts);
    const controls = fleet.element('div', null, 'rollout-controls');
    const output = fleet.element('span', null, 'form-result');
    output.setAttribute('role', 'status');
    if (rollout.kind === 'stable' && rollout.percentage < 100) {
      const label = fleet.element('label');
      const percent = fleet.element('input');
      percent.type = 'number';
      percent.min = Math.min(100, rollout.percentage + 1);
      percent.max = 100;
      percent.step = 1;
      percent.value = 100;
      label.append(fleet.element('span', I18n.message('Expand to (%)')), percent);
      const expand = fleet.element('button', I18n.message('Expand rollout'));
      expand.addEventListener('click', () => fleet.action(expand, output, async () => {
        if (!percent.reportValidity()) return;
        await fleet.request(`/admin/api/rollouts/${rollout.id}`, { percentage: Number(percent.value) }, 'PATCH');
        await Promise.all([loadRollouts(), loadDashboard()]);
      }));
      controls.append(label, expand);
    }
    if (!rollout.ended_at && rollout.outcomes?.failed) {
      const retry = fleet.element('button', I18n.message('Retry failed clocks'), 'secondary');
      retry.addEventListener('click', () => fleet.action(retry, output, async () => {
        await fleet.request(`/admin/api/rollouts/${rollout.id}/retry`, {});
        await Promise.all([loadRollouts(), loadDashboard()]);
      }));
      controls.append(retry);
    }
    if (!rollout.ended_at) {
      const pause = fleet.element('button', I18n.message(rollout.paused ? 'Resume' : 'Pause'), 'secondary');
      pause.addEventListener('click', () => fleet.action(pause, output, async () => {
        await fleet.request(`/admin/api/rollouts/${rollout.id}`, { paused: !rollout.paused }, 'PATCH');
        await Promise.all([loadRollouts(), loadDashboard()]);
      }));
      controls.append(pause);
      if (rollout.kind === 'candidate') {
        const finish = fleet.element('button', I18n.message('Return test clocks to stable'), 'secondary');
        finish.addEventListener('click', () => fleet.action(finish, output, async () => {
          await fleet.request(`/admin/api/rollouts/${rollout.id}/finish-candidate`, {});
          await Promise.all([loadRollouts(), loadDashboard()]);
        }));
        controls.append(finish);
      }
    }
    controls.append(output);
    card.append(controls);
    if (!rollout.ended_at) card.append(fleet.element('p', I18n.message('Pause stops new installation authorizations. An installation already started may still finish.'), 'hint'));
    const detail = fleet.element('details');
    detail.append(fleet.element('summary', I18n.message('Clock results')));
    const wrapper = fleet.element('div', null, 'table-wrap');
    const table = fleet.element('table');
    const head = fleet.element('thead');
    const header = fleet.element('tr');
    ['Clock', 'Status', 'Reason'].forEach((label) => header.append(fleet.element('th', I18n.message(label))));
    head.append(header);
    table.append(head);
    const body = fleet.element('tbody');
    const deviceByInstall = new Map(devices.map((item) => [item.installation_id, item]));
    for (const target of rollout.targets || []) {
      const row = fleet.element('tr');
      const device = deviceByInstall.get(target.installation_id);
      const deviceId = target.device_id ?? device?.id;
      const cell = fleet.element('td');
      const link = fleet.element('a', device?.friendly_name || target.installation_id.slice(0, 8));
      if (deviceId) link.href = `/admin/devices/${deviceId}`;
      cell.append(link);
      if (device?.friendly_name) cell.append(fleet.element('small', target.installation_id.slice(0, 8)));
      row.append(cell, fleet.element('td', fleet.label(target.status)), fleet.element('td', I18n.message(target.reason ? fleet.label(target.reason) : '—')));
      body.append(row);
    }
    table.append(body);
    wrapper.append(table);
    detail.append(wrapper);
    card.append(detail);
    return card;
  }

  async function loadRollouts() {
    const target = document.querySelector('#rollouts');
    if (!target) return;
    try {
      const data = await fleet.request('/admin/api/rollouts', undefined, 'GET');
      target.replaceChildren();
      if (!data.rollouts.length) target.append(fleet.element('p', I18n.message('No deployments yet. Start with a candidate on your own clocks.'), 'empty'));
      data.rollouts.forEach((rollout) => target.append(renderRollout(rollout)));
    } catch (error) {
      I18n.text(target, error.message, false);
    }
  }

  async function loadChoices() {
    const [releaseData, deviceData] = await Promise.all([
      fleet.request('/admin/api/releases', undefined, 'GET'),
      fleet.request('/admin/api/devices', undefined, 'GET'),
    ]);
    releases = releaseData.releases;
    devices = deviceData.devices;
    fillReleases();
  }

  if (kind) {
    kind.addEventListener('change', () => {
      const stable = kind.value === 'stable';
      document.querySelector('#stable-options').hidden = !stable;
      document.querySelector('#candidate-options').hidden = stable;
      I18n.text(document.querySelector('#start-deployment'), stable ? 'Mark stable and start rollout' : 'Send candidate to selected clocks');
      fillReleases();
    });
  }
  releaseSelect?.addEventListener('change', fillCandidates);
  document.querySelector('#candidate-search')?.addEventListener('input', filterCandidates);
  document.querySelector('#deployment-form')?.addEventListener('submit', (event) => {
    event.preventDefault();
    const result = document.querySelector('#deployment-result');
    fleet.action(event.submitter, result, async () => {
      const body = { release_id: Number(releaseSelect.value), kind: kind.value };
      if (body.kind === 'candidate') {
        body.installation_ids = [...candidateList.querySelectorAll('input:checked')].map((input) => input.value);
        if (!body.installation_ids.length) throw new Error('Select at least one test clock.');
      } else {
        body.percentage = Number(document.querySelector('#initial-percentage').value);
      }
      await fleet.request('/admin/api/rollouts', body);
      I18n.text(result, 'Deployment created. Clocks receive offers at their next check-in.');
      await Promise.all([loadRollouts(), loadDashboard()]);
    });
  });

  document.querySelector('#refresh')?.addEventListener('click', () => {
    Promise.all([loadDashboard(), loadRollouts()]);
  });
  document.querySelector('#sync')?.addEventListener('click', (event) => {
    fleet.action(event.currentTarget, document.querySelector('#sync-result'), async () => {
      const data = await fleet.request('/admin/api/releases/sync', {});
      I18n.text(document.querySelector('#sync-result'), I18n.message('Imported {0}; unchanged {1}; errors {2}.', [data.imported, data.unchanged, data.errors.length]));
      await Promise.all([loadChoices(), loadDashboard()]);
    });
  });

  (async () => {
    try {
      await Promise.all([loadChoices(), loadDashboard(), loadRollouts()]);
    } catch (error) {
      const out = document.querySelector('#deployment-result');
      if (out) I18n.text(out, error.message, false);
    }
  })();
})();
