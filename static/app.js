const app = document.getElementById("app");
const toast = document.getElementById("toast");
let state, openId = null, rec = null, busy = false, ideas = [];
let typed = null; // a message being typed, or null when the box is closed
let live = null; // the turns of a live conversation, newest first
let spoken = null; // what you just said, until you choose whose voice to send it in
const MAX_SECONDS = 28; // Sarvam's speech-to-text takes up to 30 seconds per request
const RATE = 16000;
const OWN_VOICE_SECONDS = 5; // the shortest recording that Sarvam can copy a voice from
const SURE = 0.93; // if Sarvam Prism is less sure that a translation says the same, the page warns you

// ---------- helpers ----------
function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k in node && k !== "list") node[k] = v;
    else node.setAttribute(k, v);
  }
  node.append(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));
  return node;
}
function say(text) {
  toast.textContent = text;
  toast.hidden = false;
  clearTimeout(say.t);
  say.t = setTimeout(() => (toast.hidden = true), 6000);
}
async function api(path, body) {
  const file = body instanceof Blob; // a voice note or a photo
  let res;
  try {
    res = await fetch(path, body && { method: "POST", headers: { "Content-Type": file ? "application/octet-stream" : "application/json" },
      body: file ? body : JSON.stringify(body) });
  } catch {
    throw new Error(["localhost", "127.0.0.1"].includes(location.hostname) ? "The app is not running. Start it again with: python app.py"
      : "The demo can't be reached. Check your internet connection and try again.");
  }
  const tries = res.headers.get("X-Tries-Left"); // only from the public demo
  if (tries) document.getElementById("tries").textContent = tries === "1" ? "1 try" : `${tries} tries`;
  const data = await res.json().catch(() => null);
  if (!res.ok || !data) throw new Error(data?.error || "The app did not answer properly. Reload the page and try again.");
  return data;
}
const languageName = (code) => state.languages[code];
const speaks = (code) => state.voice_languages.includes(code);
const languageSelect = (value, voiceOnly) => el("select", { name: "language", required: true },
  Object.entries(state.languages).filter(([code]) => !voiceOnly || speaks(code)).map(([code, name]) =>
    el("option", { value: code, selected: code === value }, speaks(code) ? name : `${name} (your messages go as text)`)));
const daysSince = (t) => Math.floor((Date.now() / 1000 - t) / 86400);
function when(t) {
  const d = daysSince(t);
  return d < 1 ? "less than a day ago" : d === 1 ? "1 day ago" : `${d} days ago`;
}
const dueIn = (p) => (p.urgent ? -Infinity : p.last_contact ? p.every_days - (Date.now() / 1000 - p.last_contact) / 86400 : -999);
const person = () => state.people.find((p) => p.id === openId);
const ownVoice = (p) => state.profile.own_voice && speaks(p.language);

// ---------- audio ----------
// One byte for each sample, with finer steps for quiet sounds (μ-law). It is a third of the size of a WAV sent as text,
// so a voice note uploads quickly on a slow connection.
async function toSound(blob) {
  const ctx = new OfflineAudioContext(1, 1, RATE); // decoding also resamples to 16 kHz
  let audio;
  try {
    audio = await ctx.decodeAudioData(await blob.arrayBuffer());
  } catch {
    throw new Error("That file could not be read as audio. Try an MP3, M4A, WAV or WhatsApp voice note.");
  }
  if (audio.duration > state.minutes * 60) throw new Error(`That voice note is longer than ${state.minutes} minute${state.minutes > 1 ? "s" : ""}. Choose a shorter one.`);
  if (audio.length < RATE / 4) throw new Error("That was too short. Tap the button, speak, then tap again.");
  const mono = new Float32Array(audio.length);
  for (let c = 0; c < audio.numberOfChannels; c++) audio.getChannelData(c).forEach((s, i) => (mono[i] += s / audio.numberOfChannels));
  return new Blob([Uint8Array.from(mono, (s) => (s < 0 ? 128 : 0) + Math.round(127 * Math.log1p(255 * Math.min(Math.abs(s), 1)) / Math.log(256)))]);
}
async function photoToJpeg(file, longest) {
  let image;
  try {
    image = await createImageBitmap(file);
  } catch {
    throw new Error("That photo could not be opened. Try a JPG or PNG.");
  }
  const scale = Math.min(1, longest / Math.max(image.width, image.height));
  const canvas = el("canvas", { width: Math.round(image.width * scale), height: Math.round(image.height * scale) });
  canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
  return new Promise((done) => canvas.toBlob(done, "image/jpeg", 0.85));
}
async function startRecording(kind) {
  if (rec || busy) return;
  if (live) { // iPhones let a page play sound later only if it has played some during a tap
    voice.src = SILENCE;
    voice.play().catch(() => {});
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch {
    if (kind === "send") typeInstead();
    return say(`The microphone is blocked. Allow it from the icon in the address bar, ${kind === "send" ? "or type your message." : "then try again."}`);
  }
  const recorder = new MediaRecorder(stream), parts = [];
  const ctx = new AudioContext(), meter = ctx.createAnalyser(), data = new Uint8Array(256);
  ctx.createMediaStreamSource(stream).connect(meter);
  const started = Date.now();
  recorder.ondataavailable = (e) => parts.push(e.data);
  recorder.onstop = () => {
    clearInterval(timer);
    stream.getTracks().forEach((t) => t.stop());
    ctx.close();
    const cancelled = rec?.cancelled;
    rec = null;
    if (!cancelled) (live ? liveTurn : submit)(kind, new Blob(parts, { type: recorder.mimeType }));
  };
  const timer = setInterval(() => {
    const seconds = (Date.now() - started) / 1000, left = MAX_SECONDS - seconds;
    if (left <= 0) return recorder.state === "recording" && recorder.stop();
    meter.getByteTimeDomainData(data);
    const level = Math.max(...data.map((v) => Math.abs(v - 128))) / 128;
    document.querySelector(".mic.on")?.style.setProperty("--level", level.toFixed(2));
    const clock = document.getElementById("clock");
    if (clock) clock.textContent = kind === "send" && ownVoice(person()) && seconds < OWN_VOICE_SECONDS
      ? `Listening. Your own voice needs ${OWN_VOICE_SECONDS} seconds or more.` : `Listening. ${Math.ceil(left)} seconds left.`;
  }, 100);
  rec = { recorder, kind };
  recorder.start();
  render();
}
function stopRecording(cancel) {
  if (!rec) return;
  rec.cancelled = cancel;
  rec.recorder.stop();
}
async function submit(kind, blob, text, { sample, again } = {}) {
  const id = openId;
  busy = kind;
  render();
  try {
    const body = text ? { text } : kind === "letter" || kind === "photo" ? await photoToJpeg(blob, kind === "letter" ? 2400 : 1200) : again || await toSound(blob);
    const note = await api(`/api/people/${id}/${kind}${sample ? "?sample=1" : ""}`, body);
    ideas = [];
    if (text) typed = null;
    state = await api("/api/state");
    spoken = kind === "send" && !text && state.profile.own_voice === null ? body : null;
    busy = false;
    render();
    if (openId !== id) return;
    const card = document.querySelector(".note");
    card.scrollIntoView({ block: "nearest" });
    if (note.audio) card.querySelector("audio").play().catch(() => {});
  } catch (e) {
    busy = false;
    render();
    say(e.message);
  }
}
const voice = new Audio(); // speaks for you in a live conversation
const SILENCE = `data:audio/wav;base64,UklGRqYMAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YYIMAAAA${"AAAA".repeat(1067)}`; // a tenth of a second
function speak(turn) {
  voice.src = `data:audio/mpeg;base64,${turn.audio}`;
  voice.play().catch(() => say("Tap Play again to hear it."));
}
async function liveTurn(who, blob, question) {
  const id = openId, talk = live;
  busy = who;
  render();
  try {
    const turn = await api(`/api/people/${id}/live?who=${who}`, question ? { text: question.text } : await toSound(blob));
    if (live === talk) {
      talk.unshift(turn);
      if (turn.audio) speak(turn);
    }
    if (question) state = await api(`/api/people/${id}/asked`, { item: question.id });
  } catch (e) {
    say(e.message);
  }
  busy = false;
  render();
}
async function endTalk() {
  const id = openId, turns = live.map((t) => ({ who: t.who, text: t.who === "me" ? t.original : t.translated })).reverse();
  voice.pause();
  busy = "call";
  render();
  try {
    if (turns.length) {
      await api(`/api/people/${id}/call`, { turns });
      state = await api("/api/state");
    }
    live = null;
  } catch (e) {
    say(e.message);
  }
  busy = false;
  render();
  scrollTo(0, 0);
}
async function trySample(kind, which) {
  const id = openId;
  busy = kind;
  render();
  try {
    const file = kind !== "receive" ? await fetch(`/sample-${kind}.jpg`)
      : await fetch(`data:audio/mpeg;base64,${(await api(`/api/people/${id}/sample`, { which })).audio}`);
    const blob = await file.blob();
    if (openId === id) return submit(kind, blob, null, { sample: true });
    busy = false;
    render();
  } catch (e) {
    busy = false;
    render();
    say(e.message);
  }
}
async function share(note, p) {
  if (!note.audio) {
    if (navigator.share) {
      try { return await navigator.share({ text: note.translated }); } catch (e) { if (e.name === "AbortError") return; }
    }
    await navigator.clipboard.writeText(note.translated);
    return say("Copied. Paste it in WhatsApp to send it.");
  }
  const blob = await (await fetch(`/audio/${note.audio}`)).blob();
  const file = new File([blob], `for-${p.name.replace(/[^\p{L}\p{N}]+/gu, "-")}.mp3`, { type: "audio/mpeg" });
  const text = note.own_voice ? "This is my voice, translated with Apnapan." : "Translated with Apnapan.";
  if (navigator.canShare?.({ files: [file] })) {
    try { return await navigator.share({ files: [file], text }); } catch (e) { if (e.name === "AbortError") return; }
  }
  const url = URL.createObjectURL(blob);
  el("a", { href: url, download: file.name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  say("Saved to your downloads. Attach it in WhatsApp to send it.");
}

// ---------- screens ----------
async function send(path, body) {
  try { state = await api(path, body); render(); return true; } catch (e) { say(e.message); return false; }
}
function formScreen(title, intro, fields, button, path, after) {
  const submitBtn = el("button", { className: "btn" }, button);
  return el("section", {}, state.people.length ? el("button", { className: "link", onclick: render }, "Back") : null, el("h1", {}, title), el("p", { className: "soft" }, intro),
    el("form", { className: "sheet", onsubmit: async (e) => {
      e.preventDefault();
      submitBtn.disabled = true;
      if (await send(path, Object.fromEntries(new FormData(e.target)))) after?.();
      submitBtn.disabled = false;
    } }, fields, el("div", {}, submitBtn)));
}
const keyScreen = () => formScreen("Connect Sarvam", el("span", {}, "Create an API key on ",
  el("a", { href: "https://indus.sarvam.ai/", target: "_blank", rel: "noopener" }, "Indus"),
  " and paste it here. It is saved only on this computer, in a file called .env."),
  [el("label", {}, "API key", el("input", { name: "key", type: "password", required: true, autocomplete: "off" }))],
  "Check and save key", "/api/key");
const choice = (name, value, title, detail, checked) => el("label", { className: "choice" },
  el("input", { type: "radio", name, value, required: true, checked }), el("span", {}, title, el("small", {}, detail)));
const profileScreen = () => formScreen(...(state.profile ? ["Your details", "Speak in this language. Your family will hear you in theirs."]
  : ["Your voice, in their language", "Say something in the language you speak. Your grandmother hears it in hers. First, a little about you."]),
  [el("label", {}, "Your name", el("input", { name: "name", required: true, maxLength: 60, value: state.profile?.name || "" })),
   el("label", {}, "Language you speak", languageSelect(state.profile?.language || "en-IN", true)),
   el("fieldset", {}, el("legend", {}, "Whose voice should they hear?"),
     choice("whose_voice", "own", "My own voice", "Sarvam copies it from each recording you make. Apnapan keeps the finished voice note, not your recording.", state.profile?.own_voice === true),
     choice("whose_voice", "standard", "A standard voice", "Also used when a recording is shorter than 5 seconds.", state.profile?.own_voice === false)),
   el("label", {}, "Speak as", el("select", { name: "voice" },
     ["Female", "Male"].map((v) => el("option", { value: v, selected: v === state.profile?.voice }, v))),
     el("small", {}, "Sets the standard voice, and grammar such as कर रही हूँ or कर रहा हूँ."))],
  "Save", "/api/profile");
const personScreen = () => formScreen("Who do you want to stay close to?", "Start with the person you keep meaning to call.",
  [el("label", {}, "Name", el("input", { name: "name", required: true, maxLength: 60, placeholder: "Nani", value: state.public ? "Nani" : "" })),
   el("label", {}, "Who they are to you", el("input", { name: "relation", required: true, maxLength: 40, placeholder: "Grandmother", value: state.public ? "Grandmother" : "" })),
   el("label", {}, "Language they speak", languageSelect("hi-IN")),
   el("label", {}, "How often you want to talk", el("select", { name: "every_days" },
     [[1, "Every day"], [3, "Every 3 days"], [7, "Every week"], [14, "Every 2 weeks"], [30, "Every month"]]
       .map(([v, t]) => el("option", { value: v, selected: v === 7 }, t)))),
   el("label", {}, el("span", {}, "Phone number ", el("small", {}, "(optional)")), el("input", { name: "phone", type: "tel", maxLength: 20 }))],
  "Add to family", "/api/people", () => openPerson(state.people.at(-1)));

function openPerson(p) {
  openId = p.id;
  ideas = [];
  typed = null;
  spoken = null;
  render();
  scrollTo(0, 0);
}
// The first question about the note that sounds urgent, or else about the latest one.
function askFirst(p) {
  const from = p.urgent ? p.notes.findLast((n) => n.urgent)?.at : p.ask_next.at(-1).from;
  return p.ask_next.find((q) => q.from === from) || p.ask_next.at(-1);
}
function homeScreen() {
  const people = [...state.people].sort((a, b) => dueIn(a) - dueIn(b));
  const due = people.filter((p) => dueIn(p) <= 0);
  const title = !due.length ? "You're in touch with everyone"
    : due[0].urgent ? `Call ${due[0].name} today` : `${due[0].name} would love to hear from you`;
  return el("section", {}, el("h1", {}, title),
    el("ul", { className: "people" }, people.map((p) => el("li", {},
      el("button", { className: "person sheet", onclick: () => openPerson(p) },
        el("strong", {}, p.name),
        el("span", { className: "mark" + (p.urgent ? " urgent" : dueIn(p) > 0 ? " ok" : "") },
          p.urgent ? "Call today" : dueIn(p) > 0 ? "In touch" : "Time to talk"),
        el("span", { className: "soft" }, `${p.relation}, speaks ${languageName(p.language)}. `,
          p.last_contact ? `Last in touch ${when(p.last_contact)}.` : "Nothing sent yet."),
        p.ask_next.length ? el("span", { className: "ask" }, `Ask: ${askFirst(p).text}`) : null)))),
    el("div", { className: "row" },
      el("button", { className: "btn", onclick: () => show(personScreen()) }, "Add someone"),
      el("button", { className: "btn plain", onclick: () => show(profileScreen()) }, "Your details")));
}
// Prism is less sure about one to three words, such as "Hi!", even when they are right.
const inDoubt = (n) => (n.original.trim().split(/\s+/).length > 3 ? n.sure < SURE : n.sure <= 0.5);
// How sure Sarvam Prism is that a translation says the same, and what to do if it has doubts.
function certainty(n, p) {
  const percent = `${Math.min(99, Math.round(n.sure * 100))}% sure that it says the same.`;
  if (!inDoubt(n)) return n.sure >= SURE && el("p", { className: "soft" }, `Sarvam Prism is ${percent}`);
  return el("p", { className: "warn" }, n.sure < 0.75 ? "This may not say the same. " : `Sarvam Prism is only ${percent} `,
    n.kind === "sent" ? "Read it translated back before you share it." : `Ask ${p.name} about it when you call.`);
}
function noteCard(n, p) {
  const sent = n.kind === "sent";
  const what = { letter: "Letter", photo: "Photo" }[n.medium];
  const from = n.kind === "call" ? `You talked with ${p.name}` : n.sample ? `Sample ${(what || "Reply").toLowerCase()}` : what ? `${what} from ${p.name}` : p.name;
  return el("article", { className: `note sheet ${n.kind}` },
    el("div", { className: "who" }, el("span", {}, sent ? `You, in ${n.own_voice ? "your own voice" : languageName(n.language || p.language)}` : from),
      el("time", {}, new Date(n.at * 1000).toLocaleString([], { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" }))),
    n.photo && el("img", { src: `/photos/${n.photo}`, alt: "" }),
    el("p", { className: "main" }, n.translated),
    n.urgent && p.urgent && el("div", { className: "row urgent" }, el("strong", { className: "warn" }, `This sounds important. Call ${p.name} today.`),
      p.phone && el("a", { className: "btn", href: `tel:${p.phone}` }, `Call ${p.name}`)),
    n.audio && el("audio", { controls: true, src: `/audio/${n.audio}` }),
    n.hint && el("p", { className: "soft" }, n.hint),
    n.say && el("p", { className: "say" }, el("strong", {}, "Say it yourself: "), n.say),
    n.original !== n.translated && el("p", { className: "soft" }, sent ? "You said: " : "In their words: ", n.original),
    n.back && el("p", { className: "soft" }, `${p.name} ${n.audio ? "hears" : "reads"}, translated back: `, n.back),
    n.sure != null && certainty(n, p),
    n.warning && el("p", { className: "warn" }, n.warning),
    sent && el("button", { className: "btn plain", onclick: () => share(n, p).catch((e) => say(e.message)) }, n.audio ? "Share voice note" : "Share message"));
}
function typeInstead() {
  typed ??= "";
  render();
  document.querySelector("textarea")?.focus();
}
function typingBox(p) {
  return el("form", { className: "typed", onsubmit: (e) => { e.preventDefault(); if (typed.trim()) submit("send", null, typed.trim()); } },
    el("textarea", { "aria-label": `Your message to ${p.name}`, placeholder: `Write in ${languageName(state.profile.language)}`, rows: 3, maxLength: 500,
      required: true, value: typed, oninput: (e) => { typed = e.target.value; } }),
    el("button", { className: "btn" }, speaks(p.language) ? "Make a voice note" : "Translate"));
}
function voiceOffer(p) {
  const long = spoken.size >= OWN_VOICE_SECONDS * RATE;
  const choose = (whose_voice, voice) => async () => {
    const body = spoken;
    spoken = null;
    if (!(await send("/api/voice", { whose_voice, voice })) || whose_voice !== "own") return;
    if (long) submit("send", null, null, { again: body });
    else say(`Now tap to speak, for ${OWN_VOICE_SECONDS} seconds or more.`);
  };
  return el("div", { className: "sheet offer" }, el("strong", {}, `Want ${p.name} to hear your own voice?`),
    el("p", { className: "soft" }, long ? "Sarvam copies it from what you just said." : `Sarvam copies it from a recording of ${OWN_VOICE_SECONDS} seconds or more.`,
      " Apnapan keeps the finished voice note, not your recording."),
    el("div", { className: "row" },
      el("button", { className: "btn", onclick: choose("own", "Female") }, "Yes, speaking as a woman"),
      el("button", { className: "btn", onclick: choose("own", "Male") }, "Yes, speaking as a man"),
      el("button", { className: "link", onclick: choose("standard") }, "No, keep this voice")));
}
function languageLine(p) {
  const me = state.profile, names = Object.entries(state.languages);
  const pick = (label, value, options, change) => el("select", { "aria-label": label, onchange: (e) => {
    spoken = null;
    ideas = [];
    send(...change(e.target.value));
  } }, options.map(([code, name]) => el("option", { value: code, selected: code === value }, name)));
  const speakIn = (change) => [`/api/people/${p.id}/languages`, { mine: me.language, theirs: p.language, ...change }];
  return el("p", { className: "languages" },
    el("span", {}, "You speak ", pick("Language you speak", me.language, names.filter(([code]) => speaks(code)), (mine) => speakIn({ mine }))), " ",
    el("span", {}, `${p.name} ${speaks(p.language) ? "hears" : "reads"} `, pick(`Language for ${p.name}`, p.language, names, (theirs) => speakIn({ theirs }))), " ",
    speaks(p.language) && el("span", {}, "in ", pick("Voice", me.own_voice ? "own" : me.voice, [["Female", "a woman's voice"], ["Male", "a man's voice"], ["own", "my own voice"]],
      (choice) => ["/api/voice", choice === "own" ? { whose_voice: "own" } : { voice: choice, whose_voice: me.own_voice ? "standard" : undefined }])));
}
function personView(p) {
  const own = ownVoice(p), first = p.demo && !p.notes.length;
  const noReply = !p.notes.some((n) => n.kind === "received" && !n.sample);
  const sample = (text, kind, which) => el("button", { className: "link", onclick: () => trySample(kind, which) }, text);
  const working = busy === "send" ? `Putting your words into ${languageName(p.language)}${own ? ", in your own voice" : ""}…` : busy === "receive" ? `Listening to ${p.name}'s note…` : busy === "letter" ? `Reading ${p.name}'s letter. This can take a minute…` : busy === "photo" ? `Looking at ${p.name}'s photo…` : "";
  const [latest, ...earlier] = [...p.notes].reverse();
  const on = rec?.kind === "send", replyOn = rec?.kind === "receive";
  const picker = el("input", { type: "file", accept: "audio/*,.opus,.ogg,.m4a", hidden: true,
    onchange: (e) => e.target.files[0] && submit("receive", e.target.files[0]) });
  const imageButton = (text, kind) => {
    const input = el("input", { type: "file", accept: "image/*", hidden: true, onchange: (e) => e.target.files[0] && submit(kind, e.target.files[0]) });
    return [el("button", { className: "btn plain", disabled: !!busy || !!rec, onclick: () => input.click() }, text), input];
  };
  return el("section", {},
    first ? [el("h1", {}, "Your voice, in their language"),
      el("p", { className: "soft" }, `Try it with ${p.name}, a grandmother who speaks only ${languageName(p.language)}. Tap the button and say a sentence or two.`)]
      : [el("button", { className: "link", onclick: goHome }, "Back to family"), el("h1", {}, p.name),
        el("p", { className: "soft" }, `${p.relation}, speaks ${languageName(p.language)}`)],
    el("div", { className: "sheet talk" },
      el("button", { className: "mic" + (on ? " on" : ""), disabled: !!busy || replyOn, onclick: () => (on ? stopRecording() : startRecording("send")) }, on ? "Stop and translate" : "Tap to speak"),
      working || on ? el("p", { id: on ? "clock" : "" }, working || "Listening.") : languageLine(p),
      own && !working && !on && el("p", { className: "soft" }, `Speak for ${OWN_VOICE_SECONDS} seconds or more.`),
      !busy && !rec && el("div", { className: "row links" },
        el("button", { className: "link", onclick: async (e) => {
          e.target.disabled = true; e.target.textContent = "Thinking of ideas…";
          try { ideas = (await api(`/api/people/${p.id}/suggest`, {})).ideas; } catch (err) { say(err.message); }
          if (openId === p.id && !rec && !busy) render();
        } }, "Not sure what to say?"),
        typed === null && el("button", { className: "link", onclick: typeInstead }, "Type it instead")),
      typed !== null && !busy && !rec && typingBox(p),
      ideas.length && !busy && !rec ? el("div", { className: "ideas" }, el("span", { className: "soft" }, "Say one yourself, or tap to send it as written."),
        ideas.map((i) => el("button", { onclick: () => submit("send", null, i) }, i))) : null),
    latest && el("div", { className: "latest" }, noteCard(latest, p), spoken && !busy && !rec && voiceOffer(p)),
    el("h2", {}, `Got a reply from ${p.name}?`),
    replyOn && el("p", { id: "clock" }, "Listening."),
    el("div", { className: "row" },
      el("button", { className: "btn", disabled: !!busy || !!rec, onclick: () => picker.click() }, "Choose voice note"), picker,
      el("button", { className: "btn plain", disabled: !!busy || on, onclick: () => (replyOn ? stopRecording() : startRecording("receive")) }, replyOn ? "Stop and translate" : "Record it here"),
      imageButton("Read a letter", "letter"), imageButton("Ask about a photo", "photo")),
    noReply && !busy && !rec && el("p", { className: "soft samples" }, "Nothing yet? Try ",
      speaks(p.language) && [sample("a sample reply", "receive", "news"), ", ", sample("one that says “don’t worry”", "receive", "worry"), p.language === "hi-IN" ? ", " : " or "],
      p.language === "hi-IN" && [sample("a sample letter", "letter"), " or "], sample("a sample photo", "photo"), "."),
    p.ask_next.length ? [el("h2", {}, "Ask next time"), el("ul", { className: "asks" }, p.ask_next.map((q) =>
      el("li", {}, q.text, el("button", { disabled: !!busy || !!rec, onclick: () => send(`/api/people/${p.id}/asked`, { item: q.id }) }, "Asked"))))] : null,
    el("h2", {}, "Talk together"),
    speaks(p.language) && p.language !== state.profile.language && el("p", { className: "soft" }, `Apnapan can interpret live. You speak ${languageName(state.profile.language)}, ${p.name} hears ${languageName(p.language)}, and you read the answer.`),
    el("div", { className: "row" },
      p.phone && el("a", { className: "btn", href: `tel:${p.phone}` }, `Call ${p.name}`),
      speaks(p.language) && p.language !== state.profile.language && el("button", { className: "btn plain", disabled: !!busy || !!rec, onclick: () => { live = []; render(); scrollTo(0, 0); } }, "Interpret for us"),
      el("button", { className: "btn plain", disabled: !!busy || !!rec, onclick: async () => { if (await send(`/api/people/${p.id}/called`, {})) say(`Call with ${p.name} noted.`); } }, "We talked today")),
    earlier.length ? [el("h2", {}, "Earlier"), earlier.map((n) => noteCard(n, p))] : null,
    !first && el("button", { className: "link", disabled: !!busy || !!rec, onclick: (e) => {
      if (e.target.dataset.sure) { openId = null; return send(`/api/people/${p.id}/remove`, {}); }
      e.target.dataset.sure = "1"; e.target.textContent = `Tap again to delete ${p.name} and all their notes`;
    } }, `Remove ${p.name}`));
}
function liveView(p) {
  const waiting = { me: `Putting it into ${languageName(p.language)}…`, them: `Listening to ${p.name}…`, call: "Noting what to ask next time…" }[busy];
  const mic = (who, label, language) => {
    const on = rec?.kind === who;
    return el("div", {}, el("button", { className: `mic ${who}${on ? " on" : ""}`, disabled: !!busy || (!!rec && !on),
      onclick: () => (on ? stopRecording() : startRecording(who)) }, on ? "Stop and translate" : label), el("p", {}, language));
  };
  return el("section", {},
    el("h1", {}, `Talk with ${p.name}`),
    el("p", { className: "soft" }, `In the same room, or on a call with your phone on speaker. Tell ${p.name} first that Apnapan is listening and translating.`),
    el("div", { className: "sheet talk" },
      el("div", { className: "turns" }, mic("me", "I speak", languageName(state.profile.language)), mic("them", `${p.name} speaks`, languageName(p.language))),
      el("p", { id: rec ? "clock" : "" }, waiting || (rec ? "Listening." : "Take turns. Tap a button, speak, then tap it again."))),
    live.length ? el("div", { className: "latest" }, live.map((t) => el("article", { className: `note sheet ${t.who === "me" ? "sent" : "received"}` },
      el("div", { className: "who" }, t.who === "me" ? "You" : p.name),
      el("p", { className: "main" }, t.translated),
      el("p", { className: "soft" }, t.who === "me" ? "You said: " : "In their words: ", t.original),
      inDoubt(t) && el("p", { className: "warn" }, "This may not be exact. ", t.who === "me" ? "Try saying it another way." : `Ask ${p.name} to say it again.`),
      t.audio && el("button", { className: "link", onclick: () => speak(t) }, "Play again")))) : null,
    p.ask_next.length ? [el("h2", {}, "Things to ask"), el("ul", { className: "asks" }, p.ask_next.map((q) =>
      el("li", {}, q.text, el("button", { disabled: !!busy || !!rec, onclick: () => liveTurn("me", null, q) }, "Ask for me"))))] : null,
    el("div", { className: "row end" }, el("button", { className: "btn", disabled: !!busy || !!rec, onclick: endTalk }, live.length ? "We're done" : "Back"),
      live.length ? el("span", { className: "soft" }, "Apnapan keeps a short summary, not the recordings.") : null));
}
function show(screen) { app.replaceChildren(screen); }
function render() {
  document.getElementById("demo").hidden = !state.public;
  if (!state.has_key) return show(state.public ? el("p", {}, "This demo isn't ready yet. Its owner still has to add a Sarvam key.") : keyScreen());
  if (!state.profile) return show(profileScreen());
  if (!state.people.length) return show(personScreen());
  const p = person();
  show(p ? (live ? liveView(p) : personView(p)) : homeScreen());
}
function goHome() { stopRecording(true); voice.pause(); openId = live = spoken = null; if (state) render(); }
document.getElementById("home").addEventListener("click", goHome);

// The size of the text is remembered on this device, unless the browser blocks that.
const larger = document.getElementById("larger");
function setLarger(on) {
  document.documentElement.classList.toggle("larger", on);
  larger.textContent = on ? "Smaller text" : "Larger text";
  try { localStorage.larger = on ? "yes" : ""; } catch {}
}
larger.addEventListener("click", () => setLarger(!document.documentElement.classList.contains("larger")));
try { setLarger(localStorage.larger === "yes"); } catch {}

api("/api/state").then((s) => {
  state = s;
  openId = state.people.find((p) => p.demo && !p.notes.length)?.id ?? null; // a new visitor of the public demo
  render();
}).catch((e) => say(e.message));
