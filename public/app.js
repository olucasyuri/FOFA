(() => {
  "use strict";

  const ACCESS_KEY_STORAGE = "fofa_access_key";
  const LEGACY_ACCESS_KEY_STORAGE = "jarvis_access_key";
  const VOICE_PREF_STORAGE = "fofa_voice_name";

  const NEURAL_FEMALE_HINTS = [
    "francisca", "thalita", "yara", "brenda", "elza", "giovanna", "leila", "leticia", "letícia", "manuela",
  ];
  const FEMALE_HINTS = [
    "maria", "luciana", "fernanda", "vitoria", "vitória", "camila", "heloisa", "heloísa",
    "raquel", "joana", "google português do brasil", "female", "mulher",
  ];
  const MALE_HINTS = [
    "daniel", "antonio", "antônio", "fabio", "fábio", "humberto", "julio", "júlio",
    "nicolau", "valerio", "valério", "ricardo", "thiago", "donato", "duarte", "male", "homem",
  ];

  const initialKey =
    localStorage.getItem(ACCESS_KEY_STORAGE) ||
    localStorage.getItem(LEGACY_ACCESS_KEY_STORAGE) ||
    "";
  if (initialKey && !localStorage.getItem(ACCESS_KEY_STORAGE)) {
    localStorage.setItem(ACCESS_KEY_STORAGE, initialKey);
  }

  const state = {
    sessionId: null,
    isSending: false,
    isListening: false,
    recognition: null,
    memoriesOpen: false,
    accessKey: initialKey,
    selectedVoiceName: localStorage.getItem(VOICE_PREF_STORAGE) || "",
    availableVoices: [],
    activeKaelIds: new Set(),
    kaelPollTimer: null,
  };

  const els = {
    sidebar: document.getElementById("sidebar"),
    sidebarBackdrop: document.getElementById("sidebar-backdrop"),
    openSidebarBtn: document.getElementById("open-sidebar-btn"),
    closeSidebarBtn: document.getElementById("close-sidebar-btn"),
    brandName: document.getElementById("brand-name"),
    envBadge: document.getElementById("env-badge"),
    statusPills: document.getElementById("status-pills"),
    refreshStatusBtn: document.getElementById("refresh-status-btn"),
    voiceSelect: document.getElementById("voice-select"),
    testVoiceBtn: document.getElementById("test-voice-btn"),
    sessionsList: document.getElementById("sessions-list"),
    newChatBtn: document.getElementById("new-chat-btn"),
    memoryCount: document.getElementById("memory-count"),
    toggleMemoriesBtn: document.getElementById("toggle-memories-btn"),
    memoriesPanel: document.getElementById("memories-panel"),
    accessKeyBtn: document.getElementById("access-key-btn"),
    fofaOrb: document.getElementById("fofa-orb"),
    orbStateLabel: document.getElementById("orb-state-label"),
    activeSessionTitle: document.getElementById("active-session-title"),
    autoSpeakToggle: document.getElementById("auto-speak-toggle"),
    autoSendToggle: document.getElementById("auto-send-toggle"),
    stopSpeechBtn: document.getElementById("stop-speech-btn"),
    chatStream: document.getElementById("chat-stream"),
    welcomeScreen: document.getElementById("welcome-screen"),
    interimBar: document.getElementById("interim-bar"),
    micBtn: document.getElementById("mic-btn"),
    chatInput: document.getElementById("chat-input"),
    sendBtn: document.getElementById("send-btn"),
    authModal: document.getElementById("auth-modal"),
    authKeyInput: document.getElementById("auth-key-input"),
    authError: document.getElementById("auth-error"),
    authSaveBtn: document.getElementById("auth-save-btn"),
    authClearBtn: document.getElementById("auth-clear-btn"),
  };

  // --- Helpers ---

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderMarkdown(raw) {
    let text = escapeHtml(raw);
    text = text.replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, _lang, code) => {
      return `<pre><code>${code.trim()}</code></pre>`;
    });
    text = text.replace(/`([^`\n]+)`/g, "<code>$1</code>");
    text = text.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
    text = text.replace(/(^|\n)- ([^\n]+)/g, "$1• $2");
    text = text.replace(/\n/g, "<br/>");
    return text;
  }

  function stripForSpeech(raw) {
    return String(raw || "")
      .replace(/```[\s\S]*?```/g, "bloco de código.")
      .replace(/`([^`]+)`/g, "$1")
      .replace(/\*\*([^*]+)\*\*/g, "$1")
      .replace(/[#*_>-]/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .slice(0, 700);
  }

  function setOrbState(mode, label) {
    els.fofaOrb.classList.remove("state-idle", "state-listening", "state-thinking", "state-speaking");
    els.fofaOrb.classList.add(`state-${mode}`);
    els.orbStateLabel.textContent = label;
  }

  function openSidebar() {
    els.sidebar.classList.add("open");
    els.sidebarBackdrop.classList.remove("hidden");
  }

  function closeSidebar() {
    els.sidebar.classList.remove("open");
    els.sidebarBackdrop.classList.add("hidden");
  }

  async function apiFetch(path, options = {}) {
    const headers = Object.assign({ "Content-Type": "application/json" }, options.headers || {});
    if (state.accessKey) {
      headers["X-Fofa-Key"] = state.accessKey;
    }
    const resp = await fetch(path, Object.assign({}, options, { headers }));
    if (resp.status === 401) {
      showAuthModal("Chave de acesso necessária ou inválida.");
      throw new Error("Unauthorized");
    }
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Erro HTTP ${resp.status}`);
    }
    return data;
  }

  function showAuthModal(errorMsg = "") {
    els.authKeyInput.value = state.accessKey;
    if (errorMsg) {
      els.authError.textContent = errorMsg;
      els.authError.classList.remove("hidden");
    } else {
      els.authError.classList.add("hidden");
    }
    els.authModal.classList.remove("hidden");
  }

  function hideAuthModal() {
    els.authModal.classList.add("hidden");
  }

  // --- Female Portuguese Voice Selection & TTS ---

  function classifyVoiceGender(voice) {
    const name = (voice.name || "").toLowerCase();
    if (NEURAL_FEMALE_HINTS.some((hint) => name.includes(hint))) return "female-neural";
    if (FEMALE_HINTS.some((hint) => name.includes(hint))) return "female";
    if (MALE_HINTS.some((hint) => name.includes(hint))) return "male";
    return "unknown";
  }

  function scoreFemalePtVoice(voice) {
    const lang = (voice.lang || "").toLowerCase();
    const name = (voice.name || "").toLowerCase();
    let score = 0;

    if (lang === "pt-br") score += 50;
    else if (lang.startsWith("pt")) score += 25;
    else return -999;

    const gender = classifyVoiceGender(voice);
    if (gender === "female-neural") score += 40;
    else if (gender === "female") score += 30;
    else if (gender === "male") score -= 100;

    if (name.includes("natural") || name.includes("online") || name.includes("neural")) {
      score += 12;
    }
    return score;
  }

  function populateVoices() {
    if (!("speechSynthesis" in window) || !els.voiceSelect) return;
    const allVoices = window.speechSynthesis.getVoices() || [];
    const ptVoices = allVoices
      .filter((v) => v.lang && v.lang.toLowerCase().startsWith("pt"))
      .sort((a, b) => scoreFemalePtVoice(b) - scoreFemalePtVoice(a));

    state.availableVoices = ptVoices;
    els.voiceSelect.innerHTML = "";

    if (ptVoices.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "Voz padrão pt-BR (navegador)";
      els.voiceSelect.appendChild(opt);
      return;
    }

    const bestMatch = ptVoices[0];
    let matchedSaved = false;

    for (const v of ptVoices) {
      const opt = document.createElement("option");
      opt.value = v.name;
      const gender = classifyVoiceGender(v);
      const tag = gender.startsWith("female") ? " (feminina)" : gender === "male" ? " (masculina)" : "";
      opt.textContent = `${v.name} · ${v.lang}${tag}`;
      if (state.selectedVoiceName && v.name === state.selectedVoiceName) {
        opt.selected = true;
        matchedSaved = true;
      }
      els.voiceSelect.appendChild(opt);
    }

    if (!matchedSaved && bestMatch) {
      els.voiceSelect.value = bestMatch.name;
    }
  }

  function pickPreferredFemaleVoice() {
    const voices = state.availableVoices.length
      ? state.availableVoices
      : (window.speechSynthesis?.getVoices() || []).filter(
          (v) => v.lang && v.lang.toLowerCase().startsWith("pt")
        );

    if (state.selectedVoiceName) {
      const saved = voices.find((v) => v.name === state.selectedVoiceName);
      if (saved) return saved;
    }
    const sorted = [...voices].sort((a, b) => scoreFemalePtVoice(b) - scoreFemalePtVoice(a));
    return sorted[0] || null;
  }

  function stopSpeaking() {
    if ("speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
    els.stopSpeechBtn.classList.add("hidden");
    if (!state.isListening && !state.isSending) {
      setOrbState("idle", "Aguardando comando");
    }
  }

  function speakText(text, force = false) {
    if ((!force && !els.autoSpeakToggle.checked) || !("speechSynthesis" in window)) return;
    const clean = stripForSpeech(text);
    if (!clean) return;

    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(clean);
    utterance.lang = "pt-BR";
    utterance.rate = 1.03;

    const voice = pickPreferredFemaleVoice();
    if (voice) {
      utterance.voice = voice;
      const gender = classifyVoiceGender(voice);
      utterance.pitch = gender.startsWith("female") ? 1.0 : 1.08;
    } else {
      utterance.pitch = 1.08;
    }

    utterance.onstart = () => {
      els.stopSpeechBtn.classList.remove("hidden");
      setOrbState("speaking", "Falando...");
    };
    utterance.onend = () => {
      els.stopSpeechBtn.classList.add("hidden");
      if (!state.isListening && !state.isSending) {
        setOrbState("idle", "Aguardando comando");
      }
    };
    utterance.onerror = () => {
      els.stopSpeechBtn.classList.add("hidden");
      if (!state.isListening && !state.isSending) {
        setOrbState("idle", "Aguardando comando");
      }
    };
    window.speechSynthesis.speak(utterance);
  }

  // --- Speech Recognition (STT) ---

  function setupSpeechRecognition() {
    const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRecognition) {
      els.micBtn.disabled = true;
      els.micBtn.title = "Navegador sem suporte a reconhecimento de voz";
      return;
    }

    const rec = new SpeechRecognition();
    rec.lang = "pt-BR";
    rec.interimResults = true;
    rec.continuous = false;

    let finalTranscript = "";

    rec.onstart = () => {
      stopSpeaking();
      state.isListening = true;
      finalTranscript = "";
      els.micBtn.classList.add("recording");
      els.interimBar.textContent = "Ouvindo em português (pt-BR)...";
      els.interimBar.classList.remove("hidden");
      setOrbState("listening", "Ouvindo...");
    };

    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const piece = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += piece;
        } else {
          interim += piece;
        }
      }
      const display = (finalTranscript + " " + interim).trim();
      els.interimBar.textContent = display ? `“${display}”` : "Ouvindo...";
      els.chatInput.value = display;
      autoResizeInput();
    };

    rec.onerror = (event) => {
      els.interimBar.textContent = `Erro no microfone: ${event.error}`;
      setTimeout(() => els.interimBar.classList.add("hidden"), 2500);
    };

    rec.onend = () => {
      state.isListening = false;
      els.micBtn.classList.remove("recording");
      els.interimBar.classList.add("hidden");
      if (!state.isSending) {
        setOrbState("idle", "Aguardando comando");
      }
      const text = els.chatInput.value.trim();
      if (text && els.autoSendToggle.checked) {
        sendMessage(text);
      }
    };

    state.recognition = rec;
  }

  function toggleMic() {
    if (!state.recognition) return;
    if (state.isListening) {
      state.recognition.stop();
    } else {
      try {
        state.recognition.start();
      } catch (_err) {
        state.recognition.stop();
      }
    }
  }

  // --- UI Rendering ---

  function hideWelcome() {
    if (els.welcomeScreen) {
      els.welcomeScreen.classList.add("hidden");
    }
  }

  function scrollChatBottom() {
    els.chatStream.scrollTop = els.chatStream.scrollHeight;
  }

  function appendMessage(role, content, toolEvents = []) {
    hideWelcome();
    const wrapper = document.createElement("div");
    wrapper.className = `message ${role}`;

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    bubble.innerHTML = renderMarkdown(content);
    wrapper.appendChild(bubble);

    if (toolEvents && toolEvents.length > 0) {
      const traces = document.createElement("div");
      traces.className = "tool-traces";
      for (const ev of toolEvents) {
        const badge = document.createElement("span");
        badge.className = `tool-badge ${escapeHtml(ev.status || "ok")}`;
        const label = ev.status === "awaiting_approval" ? "aguardando aprovação" : (ev.status || "ok");
        badge.textContent = `${ev.tool}: ${label}`;
        traces.appendChild(badge);
      }
      wrapper.appendChild(traces);
    }

    els.chatStream.appendChild(wrapper);
    scrollChatBottom();
    return wrapper;
  }

  function appendApprovalCard(action) {
    hideWelcome();
    const card = document.createElement("div");
    card.className = "approval-card";
    card.dataset.actionId = action.id;

    const header = document.createElement("div");
    header.className = "approval-header";
    header.innerHTML = `<span>Aprovação Necessária</span><span>${escapeHtml(action.tool_name)}</span>`;

    const summary = document.createElement("div");
    summary.className = "approval-summary";
    summary.textContent = action.summary || action.tool_name;

    const pre = document.createElement("pre");
    pre.textContent = JSON.stringify(action.arguments || {}, null, 2);

    const actionsBar = document.createElement("div");
    actionsBar.className = "approval-actions";

    const approveBtn = document.createElement("button");
    approveBtn.className = "primary-btn";
    approveBtn.textContent = "Aprovar e Executar";

    const rejectBtn = document.createElement("button");
    rejectBtn.className = "danger-btn";
    rejectBtn.textContent = "Cancelar";

    approveBtn.addEventListener("click", async () => {
      approveBtn.disabled = true;
      rejectBtn.disabled = true;
      setOrbState("thinking", "Executando ação...");
      try {
        const res = await apiFetch(`/api/actions/${encodeURIComponent(action.id)}/approve`, {
          method: "POST",
        });
        const ok = res.action && res.action.status === "approved";
        actionsBar.innerHTML = `<span class="approval-resolved">${ok ? "Executada com sucesso." : "Falhou ao executar."}</span>`;
        if (ok) {
          appendMessage("assistant", `Ação concluída: **${action.summary}**`);
          speakText("Ação aprovada e executada!");
        } else {
          appendMessage("assistant", `Erro ao executar **${action.summary}**: \`${(res.result && res.result.error) || "erro desconhecido"}\``);
        }
        loadStatus();
      } catch (err) {
        approveBtn.disabled = false;
        rejectBtn.disabled = false;
        appendMessage("assistant", `Não foi possível aprovar: ${err.message}`);
      } finally {
        setOrbState("idle", "Aguardando comando");
      }
    });

    rejectBtn.addEventListener("click", async () => {
      approveBtn.disabled = true;
      rejectBtn.disabled = true;
      try {
        await apiFetch(`/api/actions/${encodeURIComponent(action.id)}/reject`, {
          method: "POST",
        });
        actionsBar.innerHTML = `<span class="approval-resolved rejected">Cancelada pelo usuário.</span>`;
        appendMessage("assistant", `Ação cancelada: **${action.summary}**`);
        loadStatus();
      } catch (err) {
        approveBtn.disabled = false;
        rejectBtn.disabled = false;
        appendMessage("assistant", `Erro ao cancelar: ${err.message}`);
      }
    });

    actionsBar.appendChild(approveBtn);
    actionsBar.appendChild(rejectBtn);

    card.appendChild(header);
    card.appendChild(summary);
    card.appendChild(pre);
    card.appendChild(actionsBar);
    els.chatStream.appendChild(card);
    scrollChatBottom();
  }

  function resetChatStream() {
    stopKaelPolling(true);
    els.chatStream.innerHTML = "";
    if (els.welcomeScreen) {
      els.chatStream.appendChild(els.welcomeScreen);
      els.welcomeScreen.classList.remove("hidden");
    }
  }

  function kaelStatusLabel(status) {
    if (status === "processing") return "Kael processando...";
    if (status === "responded") return "Respondido pelo Kael";
    if (status === "failed") return "Falha no Kael";
    return "Aguardando Kael...";
  }

  function updateKaelCardElement(card, req) {
    const statusEl = card.querySelector(".kael-status");
    if (!statusEl) return;
    statusEl.className = `kael-status ${escapeHtml(req.status || "pending")}`;
    statusEl.innerHTML = `<span class="dot"></span><span>${escapeHtml(kaelStatusLabel(req.status))}</span>`;
  }

  function appendKaelRequestCard(req) {
    hideWelcome();
    if (!req || !req.id) return;
    const existing = els.chatStream.querySelector(`.kael-card[data-kael-id="${CSS.escape(req.id)}"]`);
    if (existing) {
      updateKaelCardElement(existing, req);
      return;
    }

    const card = document.createElement("div");
    card.className = "kael-card";
    card.dataset.kaelId = req.id;

    const header = document.createElement("div");
    header.className = "kael-header";
    header.innerHTML = `
      <span>Ponte MUSE · Kael</span>
      <span class="kael-status ${escapeHtml(req.status || "pending")}">
        <span class="dot"></span><span>${escapeHtml(kaelStatusLabel(req.status))}</span>
      </span>
    `;

    const body = document.createElement("div");
    body.className = "kael-content";
    body.textContent = req.content || "";

    const meta = document.createElement("div");
    meta.className = "kael-meta";
    meta.textContent = `Tipo: ${req.request_type || "consulta"} · ID: ${req.id}`;

    card.appendChild(header);
    card.appendChild(body);
    card.appendChild(meta);
    els.chatStream.appendChild(card);
    scrollChatBottom();

    if (req.status === "pending" || req.status === "processing") {
      state.activeKaelIds.add(req.id);
      ensureKaelPolling();
    }
  }

  function stopKaelPolling(clearSet = false) {
    if (state.kaelPollTimer) {
      clearInterval(state.kaelPollTimer);
      state.kaelPollTimer = null;
    }
    if (clearSet) {
      state.activeKaelIds.clear();
    }
  }

  function ensureKaelPolling() {
    if (state.kaelPollTimer || state.activeKaelIds.size === 0) return;
    state.kaelPollTimer = setInterval(async () => {
      if (state.activeKaelIds.size === 0) {
        stopKaelPolling(false);
        return;
      }
      const ids = Array.from(state.activeKaelIds);
      for (const id of ids) {
        try {
          const data = await apiFetch(`/api/kael/requests/${encodeURIComponent(id)}`);
          const req = data.request;
          if (!req) {
            state.activeKaelIds.delete(id);
            continue;
          }
          const card = els.chatStream.querySelector(`.kael-card[data-kael-id="${CSS.escape(id)}"]`);
          if (card) updateKaelCardElement(card, req);

          if (req.status === "responded" || req.status === "failed") {
            state.activeKaelIds.delete(id);
            const alreadyRendered = els.chatStream.querySelector(
              `[data-kael-reply-id="${CSS.escape(id)}"]`
            );
            if (!alreadyRendered && req.response) {
              const title =
                req.status === "responded"
                  ? "Resposta do Kael (MUSE):"
                  : "Falha reportada pelo Kael (MUSE):";
              const msgEl = appendMessage(
                "assistant",
                `**${title}**\n\n${req.response}`,
                [{ tool: "kael_response", status: req.status, request_id: id }]
              );
              msgEl.dataset.kaelReplyId = id;
              speakText(`O Kael respondeu: ${req.response}`);
            }
            loadStatus();
          }
        } catch (_err) {
          // ignore transient poll errors
        }
      }
      if (state.activeKaelIds.size === 0) {
        stopKaelPolling(false);
      }
    }, 8000);
  }

  function renderStatus(data) {
    const name = data.name || "FOFA";
    els.brandName.textContent = name;
    els.envBadge.textContent = data.environment === "vercel" ? "nuvem · vercel" : "local · windows";
    els.memoryCount.textContent = String(data.memory_count ?? 0);

    const isSupabase = data.storage && data.storage.backend === "supabase";
    const mcpOk = Boolean((data.mcp && data.mcp.configured) || (data.muse && data.muse.configured));
    const pills = [
      { label: isSupabase ? "Supabase" : "SQLite local", ok: isSupabase },
      { label: `IA (${data.llm.provider})`, ok: data.llm.configured },
      { label: "GitHub", ok: data.github.configured },
      { label: "Vercel", ok: data.vercel.configured },
      { label: "E-mail", ok: data.email.configured },
      { label: "MCP · MUSE", ok: mcpOk },
    ];
    els.statusPills.innerHTML = pills
      .map(
        (p) =>
          `<div class="status-pill ${p.ok ? "ok" : "off"}"><span class="dot"></span><span>${escapeHtml(p.label)}</span></div>`
      )
      .join("");
  }

  // --- Data Loaders ---

  async function loadStatus() {
    try {
      const data = await apiFetch("/api/status");
      renderStatus(data);
    } catch (_err) {
      els.statusPills.innerHTML = `<div class="status-pill off">Sem conexão</div>`;
    }
  }

  async function loadSessions() {
    try {
      const data = await apiFetch("/api/sessions");
      const sessions = data.sessions || [];
      if (sessions.length === 0) {
        els.sessionsList.innerHTML = `<div class="env-badge">Nenhuma conversa ainda</div>`;
        return;
      }
      els.sessionsList.innerHTML = "";
      for (const s of sessions) {
        const item = document.createElement("div");
        item.className = `session-item ${s.id === state.sessionId ? "active" : ""}`;
        item.innerHTML = `
          <span class="session-item-title">${escapeHtml(s.title)}</span>
          <button class="session-del-btn" title="Excluir conversa">✕</button>
        `;
        item.querySelector(".session-item-title").addEventListener("click", () => {
          openSession(s.id);
          closeSidebar();
        });
        item.querySelector(".session-del-btn").addEventListener("click", async (ev) => {
          ev.stopPropagation();
          await apiFetch(`/api/sessions/${encodeURIComponent(s.id)}`, { method: "DELETE" });
          if (state.sessionId === s.id) {
            state.sessionId = null;
            els.activeSessionTitle.textContent = "FOFA Pronta";
            resetChatStream();
          }
          loadSessions();
        });
        els.sessionsList.appendChild(item);
      }
    } catch (_err) {
      // ignore if unauthorized
    }
  }

  async function openSession(sessionId) {
    try {
      const data = await apiFetch(`/api/sessions/${encodeURIComponent(sessionId)}/messages`);
      stopKaelPolling(true);
      state.sessionId = sessionId;
      els.activeSessionTitle.textContent = data.session.title || "Conversa";
      els.chatStream.innerHTML = "";
      for (const m of data.messages || []) {
        const msgEl = appendMessage(m.role, m.content, m.tool_events || []);
        const kEv = (m.tool_events || []).find((ev) => ev.tool === "kael_response" && ev.request_id);
        if (kEv) msgEl.dataset.kaelReplyId = kEv.request_id;
      }
      for (const act of data.pending_actions || []) {
        appendApprovalCard(act);
      }
      for (const kreq of data.kael_requests || []) {
        if (kreq.status === "pending" || kreq.status === "processing") {
          appendKaelRequestCard(kreq);
        }
      }
      loadSessions();
    } catch (err) {
      appendMessage("assistant", `Erro ao abrir conversa: ${err.message}`);
    }
  }

  async function loadMemories() {
    try {
      const data = await apiFetch("/api/memories");
      const memories = data.memories || [];
      els.memoryCount.textContent = String(memories.length);
      if (memories.length === 0) {
        els.memoriesPanel.innerHTML = `<div class="env-badge">Sem memórias salvas.</div>`;
        return;
      }
      els.memoriesPanel.innerHTML = "";
      for (const mem of memories) {
        const div = document.createElement("div");
        div.className = "memory-item";
        div.innerHTML = `
          <div><small>${escapeHtml(mem.category)}</small>${escapeHtml(mem.content)}</div>
          <button class="session-del-btn" title="Apagar memória">✕</button>
        `;
        div.querySelector("button").addEventListener("click", async () => {
          await apiFetch(`/api/memories/${encodeURIComponent(mem.id)}`, { method: "DELETE" });
          loadMemories();
        });
        els.memoriesPanel.appendChild(div);
      }
    } catch (_err) {
      // ignore
    }
  }

  // --- Chat Submission ---

  function autoResizeInput() {
    els.chatInput.style.height = "auto";
    els.chatInput.style.height = `${Math.min(els.chatInput.scrollHeight, 140)}px`;
  }

  async function sendMessage(rawText) {
    const text = (rawText || "").trim();
    if (!text || state.isSending) return;

    state.isSending = true;
    els.sendBtn.disabled = true;
    els.chatInput.value = "";
    autoResizeInput();
    stopSpeaking();

    appendMessage("user", text);
    setOrbState("thinking", "Pensando...");

    try {
      const res = await apiFetch("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          session_id: state.sessionId,
          message: text,
        }),
      });
      state.sessionId = res.session_id;
      appendMessage("assistant", res.reply, res.tool_events || []);
      for (const action of res.pending_actions || []) {
        appendApprovalCard(action);
      }
      for (const kreq of res.kael_requests || []) {
        appendKaelRequestCard(kreq);
      }
      if (els.activeSessionTitle.textContent === "FOFA Pronta") {
        els.activeSessionTitle.textContent = text.slice(0, 42);
      }
      speakText(res.reply);
      loadSessions();
      loadStatus();
    } catch (err) {
      if (err.message !== "Unauthorized") {
        appendMessage("assistant", `Erro ao enviar mensagem: ${err.message}`);
      }
      setOrbState("idle", "Aguardando comando");
    } finally {
      state.isSending = false;
      els.sendBtn.disabled = false;
      if (!state.isListening && !window.speechSynthesis?.speaking) {
        setOrbState("idle", "Aguardando comando");
      }
    }
  }

  // --- Events ---

  els.openSidebarBtn.addEventListener("click", openSidebar);
  els.closeSidebarBtn.addEventListener("click", closeSidebar);
  els.sidebarBackdrop.addEventListener("click", closeSidebar);

  els.newChatBtn.addEventListener("click", () => {
    state.sessionId = null;
    els.activeSessionTitle.textContent = "FOFA Pronta";
    resetChatStream();
    loadSessions();
    closeSidebar();
  });

  els.refreshStatusBtn.addEventListener("click", () => {
    loadStatus();
    loadSessions();
    if (state.memoriesOpen) loadMemories();
  });

  if (els.voiceSelect) {
    els.voiceSelect.addEventListener("change", () => {
      state.selectedVoiceName = els.voiceSelect.value;
      if (state.selectedVoiceName) {
        localStorage.setItem(VOICE_PREF_STORAGE, state.selectedVoiceName);
      } else {
        localStorage.removeItem(VOICE_PREF_STORAGE);
      }
    });
  }

  if (els.testVoiceBtn) {
    els.testVoiceBtn.addEventListener("click", () => {
      speakText("Olá! Eu sou a FOFA, sua assistente pessoal. Estou pronta para te ajudar.", true);
    });
  }

  els.toggleMemoriesBtn.addEventListener("click", () => {
    state.memoriesOpen = !state.memoriesOpen;
    els.memoriesPanel.classList.toggle("hidden", !state.memoriesOpen);
    els.toggleMemoriesBtn.textContent = state.memoriesOpen ? "Ocultar" : "Ver";
    if (state.memoriesOpen) loadMemories();
  });

  els.accessKeyBtn.addEventListener("click", () => showAuthModal(""));
  els.authSaveBtn.addEventListener("click", async () => {
    state.accessKey = els.authKeyInput.value.trim();
    localStorage.setItem(ACCESS_KEY_STORAGE, state.accessKey);
    hideAuthModal();
    await loadStatus();
    await loadSessions();
  });
  els.authClearBtn.addEventListener("click", () => {
    state.accessKey = "";
    els.authKeyInput.value = "";
    localStorage.removeItem(ACCESS_KEY_STORAGE);
    localStorage.removeItem(LEGACY_ACCESS_KEY_STORAGE);
    hideAuthModal();
  });
  els.authKeyInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") els.authSaveBtn.click();
  });

  els.stopSpeechBtn.addEventListener("click", stopSpeaking);
  els.micBtn.addEventListener("click", toggleMic);
  els.sendBtn.addEventListener("click", () => sendMessage(els.chatInput.value));

  els.chatInput.addEventListener("input", autoResizeInput);
  els.chatInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage(els.chatInput.value);
    }
  });

  document.querySelectorAll(".chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      const prefill = chip.getAttribute("data-prefill");
      if (prefill) {
        els.chatInput.value = prefill;
        autoResizeInput();
        els.chatInput.focus();
        return;
      }
      const prompt = chip.getAttribute("data-prompt");
      if (prompt) sendMessage(prompt);
    });
  });

  // --- Bootstrap ---
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => undefined);
  }
  if ("speechSynthesis" in window) {
    populateVoices();
    window.speechSynthesis.onvoiceschanged = populateVoices;
  }
  setupSpeechRecognition();
  loadStatus();
  loadSessions();
})();
