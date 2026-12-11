const PIECES = {
  K: "♔", Q: "♕", R: "♖", B: "♗", N: "♘", P: "♙",
  k: "♚", q: "♛", r: "♜", b: "♝", n: "♞", p: "♟",
};

const state = {
  latest: null,
  selected: null,
  lastSpeech: "",
  corners: [],
  frameBlob: null,
  recorder: null,
  playing: false,
  playedUtterance: 0,
  volume: 40,
};

let audioCtx = null;
let voiceEpoch = 0;
let voiceNext = 0;
const voiceNodes = [];
const voiceGains = [];

function ensureAudio() {
  if (!audioCtx) audioCtx = new AudioContext();
  if (audioCtx.state === "suspended") audioCtx.resume();
  return audioCtx;
}

function stopVoice() {
  voiceEpoch += 1;
  for (const node of voiceNodes) {
    try {
      node.stop();
    } catch (error) {
      /* already finished */
    }
  }
  voiceNodes.length = 0;
  voiceGains.length = 0;
}

function schedulePcm(ctx, pcm, rate) {
  const samples = pcm.byteLength / 2;
  if (samples < 1) return;
  const audio = ctx.createBuffer(1, samples, rate);
  const channel = audio.getChannelData(0);
  const view = new DataView(pcm);
  for (let index = 0; index < samples; index += 1) {
    channel[index] = view.getInt16(index * 2, true) / 32768;
  }
  const node = ctx.createBufferSource();
  const gain = ctx.createGain();
  gain.gain.value = state.volume / 100;
  node.buffer = audio;
  node.connect(gain);
  gain.connect(ctx.destination);
  voiceGains.push(gain);
  const start = Math.max(voiceNext, ctx.currentTime + 0.02);
  node.start(start);
  voiceNext = start + audio.duration;
  voiceNodes.push(node);
}

async function playUtterance(id) {
  stopVoice();
  const epoch = voiceEpoch;
  const ctx = ensureAudio();
  voiceNext = ctx.currentTime + 0.05;
  let offset = 0;
  while (epoch === voiceEpoch) {
    let response;
    try {
      response = await fetch(`/api/voice/pcm?utterance=${id}&offset=${offset}`);
    } catch (error) {
      return;
    }
    if (!response.ok || epoch !== voiceEpoch) return;
    const payload = await response.arrayBuffer();
    if (payload.byteLength < 6 || epoch !== voiceEpoch) return;
    const header = new DataView(payload);
    const rate = header.getUint32(0, true) || 24000;
    const flag = header.getUint8(4);
    const pcm = payload.slice(6);
    if (pcm.byteLength) {
      offset += pcm.byteLength;
      schedulePcm(ctx, pcm, rate);
    }
    if (flag === 1 || flag === 2) return;
    if (!pcm.byteLength) await new Promise((resolve) => setTimeout(resolve, 40));
  }
}

const boardEl = document.querySelector("#board");
const arrowEl = document.querySelector("#arrow");
const speechEl = document.querySelector("#speech");
const commentEl = document.querySelector("#comment");
const restoreEl = document.querySelector("#restore");
const candidatesEl = document.querySelector("#candidates");
const promotionEl = document.querySelector("#promotion");
const photoEl = document.querySelector("#photo");
const videoEl = document.querySelector("#video");
const labelCanvas = document.querySelector("#labels");

function fenPieces(fen) {
  const ranks = fen.split(" ")[0].split("/");
  const map = new Map();
  ranks.forEach((rank, rankIndex) => {
    let file = 0;
    for (const char of rank) {
      if (/\d/.test(char)) {
        file += Number(char);
      } else {
        const square = String.fromCharCode(97 + file) + (8 - rankIndex);
        map.set(square, char);
        file += 1;
      }
    }
  });
  return map;
}

function squareColor(file, rank) {
  return (file + rank) % 2 === 1 ? "light" : "dark";
}

let renderedKey = "";

function renderBoard(data) {
  const flipped = data.user_color === "black";
  const key = JSON.stringify({
    fen: data.fen,
    staged: data.staged_user,
    legal: data.legal,
    selected: state.selected,
    color: data.user_color,
  });
  if (key === renderedKey && boardEl.childElementCount === 64) {
    drawArrow(data.arrow, flipped);
    return;
  }
  renderedKey = key;
  const pieces = fenPieces(data.fen);
  boardEl.innerHTML = "";
  const files = flipped ? [7, 6, 5, 4, 3, 2, 1, 0] : [0, 1, 2, 3, 4, 5, 6, 7];
  const ranks = flipped ? [0, 1, 2, 3, 4, 5, 6, 7] : [7, 6, 5, 4, 3, 2, 1, 0];
  for (const rank of ranks) {
    for (const file of files) {
      const square = String.fromCharCode(97 + file) + (rank + 1);
      const button = document.createElement("button");
      button.type = "button";
      button.className = `square ${squareColor(file, rank)}`;
      button.dataset.square = square;
      button.textContent = PIECES[pieces.get(square)] || "";
      button.setAttribute("aria-label", square);
      if (state.selected === square) button.classList.add("selected");
      if (data.staged_user && (data.staged_user.from === square || data.staged_user.to === square)) {
        button.classList.add("staged");
      }
      if (state.selected && (data.legal || []).some((uci) => uci.startsWith(state.selected) && uci.slice(2, 4) === square)) {
        button.classList.add("legal");
      }
      button.addEventListener("click", () => onSquare(square, data));
      boardEl.appendChild(button);
    }
  }
  drawArrow(data.arrow, flipped);
}

function center(square, flipped) {
  let file = square.charCodeAt(0) - 97;
  let rank = Number(square[1]) - 1;
  if (flipped) {
    file = 7 - file;
    rank = 7 - rank;
  }
  const y = flipped ? rank : 7 - rank;
  return { x: (file + 0.5) * 12.5, y: (y + 0.5) * 12.5 };
}

function drawArrow(arrow, flipped) {
  if (!arrow) {
    arrowEl.innerHTML = "";
    return;
  }
  const from = center(arrow.from, flipped);
  const to = center(arrow.to, flipped);
  arrowEl.innerHTML = `
    <defs>
      <marker id="head" markerWidth="4" markerHeight="4" refX="3" refY="2" orient="auto">
        <path d="M0,0 L4,2 L0,4 z" fill="#e0b15a"></path>
      </marker>
    </defs>
    <line x1="${from.x}" y1="${from.y}" x2="${to.x}" y2="${to.y}" stroke="#e0b15a" stroke-width="1.4" marker-end="url(#head)"></line>
  `;
}

function onSquare(square) {
  const data = state.latest;
  if (!data || !data.can_move) return;
  const pieces = fenPieces(data.fen);
  const piece = pieces.get(square);
  const mine = data.user_color === "white" ? "PNBRQK" : "pnbrqk";
  if (!state.selected) {
    if (piece && mine.includes(piece)) state.selected = square;
    renderBoard(data);
    return;
  }
  if (square === state.selected || (piece && mine.includes(piece))) {
    state.selected = piece && mine.includes(piece) && square !== state.selected ? square : null;
    renderBoard(data);
    return;
  }
  const uci = state.selected + square;
  const choices = (data.legal || []).filter((legal) => legal.startsWith(uci));
  state.selected = null;
  if (choices.length > 1) {
    postJson("/api/game/play", { move: uci });
    return;
  }
  if (choices.length === 1) postJson("/api/game/play", { move: choices[0] });
  else renderBoard(data);
}

function applyState(data) {
  state.latest = data;
  renderBoard(data);
  speechEl.textContent = data.speech || "";
  commentEl.hidden = !data.comment;
  commentEl.textContent = data.comment || "";
  restoreEl.hidden = !data.restore_instructions;
  restoreEl.textContent = data.restore_instructions || "";
  candidatesEl.innerHTML = "";
  for (const candidate of data.candidates || []) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = candidate.san;
    button.addEventListener("click", () => postJson("/api/game/candidate", { uci: candidate.uci }));
    candidatesEl.appendChild(button);
  }
  promotionEl.hidden = data.awaiting !== "promotion";
  promotionEl.innerHTML = "";
  if (data.awaiting === "promotion") {
    for (const piece of ["queen", "rook", "bishop", "knight"]) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = piece;
      button.addEventListener("click", () => postJson("/api/game/promotion", { piece }));
      promotionEl.appendChild(button);
    }
  }
  const confirm = document.querySelector("#confirm");
  const needsConfirm = data.awaiting === "ai_physical" || data.awaiting === "restore" || data.awaiting === "ambiguous";
  confirm.hidden = !needsConfirm;
  if (data.awaiting === "ai_physical") confirm.textContent = "I placed the move";
  else if (data.awaiting === "restore") confirm.textContent = "Position restored";
  else confirm.textContent = "Confirm my move";
  document.querySelector("#connection").textContent = `${data.mode} · ${data.difficulty} · ${data.turn} to move`;
  document.querySelector("#status-line").textContent = data.can_move
    ? "Your turn. Click a piece, then the square."
    : "The coach is answering.";
  const modeSelect = document.querySelector("#mode");
  if (modeSelect.value !== data.mode) modeSelect.value = data.mode;
  const latency = data.latency || {};
  const vision = latency.vision_ms == null ? "no frame yet" : `${Math.round(latency.vision_ms)} ms vision`;
  const voice = latency.voice_ms == null ? "no voice reply yet" : `${Math.round(latency.voice_ms)} ms voice reply`;
  document.querySelector("#footer").textContent = `${vision}. ${voice}.`;
  document.querySelector("#auto-commit").checked = Boolean(data.auto_commit);
  if (typeof data.volume === "number" && document.activeElement !== volumeEl) {
    state.volume = data.volume;
    volumeEl.value = String(data.volume);
  }
  drawLabels(data.labels || []);
  const device = data.device || {};
  const hello = device.hello || {};
  const missing = hello.missing || hello.camera || hello.audio || "";
  document.querySelector("#device-status").textContent = device.connected
    ? `Core connected. ${missing}`
    : "No board is connected. This page plays the voice.";
  if (data.speech) state.lastSpeech = data.speech;
  if (data.play_on_laptop && data.utterance_id && data.utterance_id !== state.playedUtterance) {
    state.playedUtterance = data.utterance_id;
    playUtterance(data.utterance_id);
  }
  if (device.connected) showLatestFrame();
}

async function postJson(url, body) {
  ensureAudio();
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : "{}",
  });
  const data = await response.json();
  if (!response.ok) {
    speechEl.textContent = data.error || data.detail || "The host could not do that.";
    return null;
  }
  if (data.fen) applyState(data);
  return data;
}

async function refresh() {
  if (state.playing) return;
  const response = await fetch("/api/state");
  if (!response.ok) return;
  applyState(await response.json());
}

document.querySelector("#new-game").addEventListener("click", () => {
  state.selected = null;
  postJson("/api/game/new", {
    user_color: document.querySelector("#color").value,
    difficulty: document.querySelector("#difficulty").value,
    mode: document.querySelector("#mode").value,
    comment_frequency: document.querySelector("#frequency").value,
  });
});

document.querySelector("#mode").addEventListener("change", (event) => {
  postJson("/api/game/mode", { mode: event.target.value });
});
document.querySelector("#difficulty").addEventListener("change", (event) => {
  postJson("/api/game/difficulty", { difficulty: event.target.value });
});
document.querySelector("#frequency").addEventListener("change", (event) => {
  postJson("/api/game/comments", { frequency: event.target.value });
});
document.querySelector("#auto-commit").addEventListener("change", (event) => {
  postJson("/api/game/auto-commit", { enabled: event.target.checked });
});
document.querySelector("#confirm").addEventListener("click", () => postJson("/api/game/confirm"));
document.querySelector("#check").addEventListener("click", () => postJson("/api/vision/check"));
document.querySelector("#hint").addEventListener("click", () => postJson("/api/game/hint"));
document.querySelector("#repeat").addEventListener("click", () => postJson("/api/game/repeat"));
const volumeEl = document.querySelector("#volume");
volumeEl.addEventListener("input", () => {
  state.volume = Number(volumeEl.value);
  for (const gain of voiceGains) gain.gain.value = state.volume / 100;
  postJson("/api/audio/volume", { volume: state.volume });
});
document.querySelector("#takeback").addEventListener("click", () => postJson("/api/game/takeback", { plies: 1 }));
document.querySelector("#full-turn").addEventListener("click", () => postJson("/api/game/takeback", { plies: 2 }));
document.querySelector("#save").addEventListener("click", () => postJson("/api/game/save"));
document.querySelector("#resume").addEventListener("click", async () => {
  const listed = await fetch("/api/game/list");
  const payload = await listed.json();
  if (!payload.games || !payload.games.length) {
    speechEl.textContent = "There is no saved game yet.";
    return;
  }
  postJson("/api/game/load", { id: payload.games[0].id });
});
document.querySelector("#send-text").addEventListener("click", sendText);
document.querySelector("#move-text").addEventListener("keydown", (event) => {
  if (event.key === "Enter") sendText();
});

function sendText() {
  const input = document.querySelector("#move-text");
  const text = input.value.trim();
  if (!text) return;
  input.value = "";
  const data = state.latest;
  if (data && data.can_move && /^(?:O-O-O|O-O|[KQRBN]?[a-h]?[1-8]?x?[a-h][1-8](?:=[QRBN])?[+#]?|[a-h][1-8][a-h][1-8][qrbn]?)$/i.test(text)) {
    postJson("/api/game/stage", { move: text });
    return;
  }
  postJson("/api/game/text", { text });
}

document.querySelector("#webcam").addEventListener("click", async () => {
  const stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
  videoEl.srcObject = stream;
  videoEl.hidden = false;
  photoEl.hidden = true;
});

document.querySelector("#grab").addEventListener("click", () => captureFrame(false));
document.querySelector("#upload").addEventListener("change", async (event) => {
  const file = event.target.files[0];
  if (!file) return;
  state.frameBlob = file;
  photoEl.src = URL.createObjectURL(file);
  photoEl.hidden = false;
  videoEl.hidden = true;
  await uploadFrame("/api/vision/preview", file);
});

photoEl.addEventListener("click", (event) => addCorner(event, photoEl, photoEl.naturalWidth, photoEl.naturalHeight));
videoEl.addEventListener("click", (event) => addCorner(event, videoEl, videoEl.videoWidth, videoEl.videoHeight));

function addCorner(event, element, width, height) {
  const rect = element.getBoundingClientRect();
  const x = (event.clientX - rect.left) * (width / rect.width);
  const y = (event.clientY - rect.top) * (height / rect.height);
  state.corners.push([x, y]);
  const names = ["a1", "h1", "h8", "a8"];
  document.querySelector("#corner-progress").textContent = `Corners: ${state.corners.map((_, index) => names[index]).join(", ")}.`;
  if (state.corners.length === 4) {
    postJson("/api/vision/calibrate", { corners: state.corners });
  }
  if (state.corners.length > 4) {
    state.corners = [[x, y]];
    document.querySelector("#corner-progress").textContent = "Corners: a1. Continue with h1, h8, and a8.";
  }
}

function drawLabels() {
  labelCanvas.hidden = true;
}

async function captureFrame(detect) {
  if (videoEl.srcObject) {
    const canvas = document.createElement("canvas");
    canvas.width = videoEl.videoWidth || 640;
    canvas.height = videoEl.videoHeight || 480;
    canvas.getContext("2d").drawImage(videoEl, 0, 0);
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.9));
    state.frameBlob = blob;
    photoEl.src = URL.createObjectURL(blob);
  }
  if (!state.frameBlob) return;
  await uploadFrame(detect ? "/api/vision/frame" : "/api/vision/preview", state.frameBlob);
}

async function uploadFrame(url, blob) {
  const body = new FormData();
  body.append("frame", blob, "frame.jpg");
  const response = await fetch(url, { method: "POST", body });
  const data = await response.json();
  if (!response.ok) {
    speechEl.textContent = data.error || "The frame was rejected.";
    return;
  }
  if (data.fen) applyState(data);
}

document.querySelector("#save-reference").addEventListener("click", async () => {
  if (videoEl.srcObject) await captureFrame(false);
  if (!state.frameBlob) {
    speechEl.textContent = "Capture a frame of the starting position first.";
    return;
  }
  await uploadFrame("/api/vision/reference", state.frameBlob);
});

document.querySelector("#watch").addEventListener("change", (event) => {
  if (!event.target.checked) return;
  const tick = async () => {
    if (!document.querySelector("#watch").checked) return;
    await captureFrame(true);
    setTimeout(tick, 1200);
  };
  tick();
});

let frameRequest = 0;

async function showLatestFrame() {
  const now = Date.now();
  if (now - frameRequest < 1500) return;
  frameRequest = now;
  const response = await fetch(`/api/vision/latest.jpg?t=${now}`);
  if (!response.ok) return;
  const blob = await response.blob();
  state.frameBlob = blob;
  photoEl.src = URL.createObjectURL(blob);
  photoEl.hidden = false;
  videoEl.hidden = true;
}

document.querySelector("#show-camera").addEventListener("click", async () => {
  await postJson("/api/device/diag/capture");
  frameRequest = 0;
  setTimeout(showLatestFrame, 800);
});
document.querySelector("#diag-capture").addEventListener("click", async () => {
  await postJson("/api/device/diag/capture");
  frameRequest = 0;
  setTimeout(showLatestFrame, 800);
});
document.querySelector("#diag-record").addEventListener("click", () => postJson("/api/device/diag/record"));
document.querySelector("#diag-tone").addEventListener("click", () => postJson("/api/device/diag/tone"));

const ptt = document.querySelector("#ptt");
ptt.addEventListener("pointerdown", startTalk);
ptt.addEventListener("pointerup", stopTalk);
ptt.addEventListener("pointerleave", stopTalk);

async function startTalk(event) {
  event.preventDefault();
  if (state.playing || (state.latest && state.latest.listening_paused)) return;
  await postJson("/api/voice/ptt/start");
  return;
  const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  const context = new AudioContext();
  const source = context.createMediaStreamSource(stream);
  const processor = context.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  processor.onaudioprocess = (audioEvent) => {
    chunks.push(new Float32Array(audioEvent.inputBuffer.getChannelData(0)));
  };
  const gain = context.createGain();
  gain.gain.value = 0;
  source.connect(processor);
  processor.connect(gain);
  gain.connect(context.destination);
  state.recorder = { stream, context, processor, chunks, rate: context.sampleRate };
}

async function stopTalk() {
  await fetch("/api/voice/ptt/stop", { method: "POST" });
  const recorder = state.recorder;
  state.recorder = null;
  if (!recorder) return;
  recorder.processor.disconnect();
  recorder.stream.getTracks().forEach((track) => track.stop());
  const length = recorder.chunks.reduce((sum, chunk) => sum + chunk.length, 0);
  const samples = new Float32Array(length);
  let offset = 0;
  for (const chunk of recorder.chunks) {
    samples.set(chunk, offset);
    offset += chunk.length;
  }
  const wav = encodeWav(samples, recorder.rate);
  await recorder.context.close();
  const body = new FormData();
  body.append("audio", new Blob([wav], { type: "audio/wav" }), "speech.wav");
  const response = await fetch("/api/voice/audio", { method: "POST", body });
  const data = await response.json();
  if (data.fen) applyState(data);
  else if (data.error) speechEl.textContent = data.error;
}

function encodeWav(samples, rate) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const write = (offset, text) => {
    for (let index = 0; index < text.length; index += 1) view.setUint8(offset + index, text.charCodeAt(index));
  };
  write(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  write(8, "WAVE");
  write(12, "fmt ");
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  write(36, "data");
  view.setUint32(40, samples.length * 2, true);
  let position = 44;
  for (const sample of samples) {
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(position, clamped * 0x7fff, true);
    position += 2;
  }
  return buffer;
}

refresh();
setInterval(refresh, 1000);
