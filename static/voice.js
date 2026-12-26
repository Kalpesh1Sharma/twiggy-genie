import { $, el, btn, field, sheet, close, notice, genie } from "./ui.js";
let recognition,
  timeout,
  activeInput,
  original,
  spoken = "",
  lang = "en-IN",
  enabled = false;
const speech = window.speechSynthesis;
export function stop(cancel = false) {
  clearTimeout(timeout);
  if (recognition) {
    const active = recognition;
    recognition = null;
    active.abort();
    if (cancel) activeInput.value = original;
  }
  if (speech) speech.cancel();
}
function listen(input) {
  stop();
  original = input.value;
  activeInput = input;
  const Engine = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!Engine)
    return unavailable("Speech recognition isn’t supported in this browser.");
  const r = (recognition = new Engine());
  r.lang = lang;
  r.interimResults = true;
  r.continuous = false;
  const draft = el("p", "dictation", original);
  const complete = () => {
    if (r !== recognition) return;
    stop();
    close();
    input.focus();
  };
  r.onresult = (e) => {
    if (r !== recognition) return;
    input.value = (
      original +
      " " +
      Array.from(e.results, (x) => x[0].transcript).join(" ")
    )
      .trim()
      .slice(0, 600);
    draft.textContent = input.value;
  };
  r.onerror = (e) => {
    if (r !== recognition) return;
    stop(true);
    unavailable(
      {
        "not-allowed": "Microphone permission was denied.",
        "language-not-supported": "This speech language isn’t supported.",
        "no-speech": "No speech detected.",
      }[e.error] || "Voice input is unavailable.",
    );
  };
  r.onend = complete;
  sheet(
    "Listening…",
    genie("listening"),
    el("p", "pulse", "Listening · review before sending"),
    draft,
    btn("Stop and edit", complete, "primary"),
    btn(
      "Cancel",
      () => {
        stop(true);
        close();
      },
      "outline",
    ),
  );
  timeout = setTimeout(() => {
    if (recognition === r) {
      stop(true);
      unavailable("Listening timed out.");
    }
  }, 30000);
  try {
    r.start();
  } catch {
    stop(true);
    unavailable("Could not start the microphone.");
  }
}
function unavailable(text) {
  sheet(
    "Voice input",
    genie("error"),
    el("p", "", text + " You can still type your message."),
    btn(
      "Use keyboard",
      () => {
        close();
        activeInput?.focus();
      },
      "primary",
    ),
  );
}
function play() {
  if (!speech || !spoken) return;
  stop();
  const u = new SpeechSynthesisUtterance(spoken);
  u.lang = lang;
  u.onerror = (e) => {
    if (!["canceled", "interrupted"].includes(e.error))
      notice("Speech unavailable. Read the text response instead.");
  };
  speech.speak(u);
}
export function speak(metrics, preview, count) {
  // Speak only fixed summaries and numeric facts. Never dictate addresses or user text.
  spoken =
    {
      placed: "Your demo order was placed.",
      recommendations: count + " options are ready to review.",
      preview: "Please review your bag. Total " + preview?.total + " rupees.",
      clarify: "Genie needs a little more information.",
      cancelled: "Your order has been cancelled.",
    }[metrics.outcome] || "Your reply is ready in chat.";
  if (lang === "hi-IN")
    spoken =
      {
        placed: "आपका डेमो ऑर्डर हो गया है।",
        recommendations: count + " विकल्प तैयार हैं।",
        preview: "बैग देख लें। कुल " + preview?.total + " रुपये।",
        clarify: "थोड़ी और जानकारी चाहिए।",
        cancelled: "ऑर्डर कैंसल हो गया है।",
      }[metrics.outcome] || "चैट में जवाब तैयार है।";
  if (enabled) play();
}
export function microphone(input) {
  const langField = field("Speech language", "", lang, {
    "en-IN": "English (India)",
    "hi-IN": "Hindi / Hinglish",
  });
  langField.input.onchange = () => (lang = langField.input.value);
  const toggle = btn(
    enabled ? "Mute replies" : "Speak replies",
    () => {
      enabled = !enabled;
      stop();
      toggle.textContent = enabled ? "Mute replies" : "Speak replies";
    },
    "outline",
  );
  toggle.disabled = !speech;
  const replay = btn("Replay last summary", play, "outline");
  replay.disabled = !spoken || !speech;
  sheet(
    "Voice settings",
    el(
      "p",
      "",
      "Your browser may process audio online. Speech fills a draft. Review and send it yourself.",
    ),
    langField.node,
    btn("Start listening", () => listen(input), "primary", "mic"),
    toggle,
    replay,
  );
}
$("sheet").addEventListener("close", () => {
  if (recognition) stop(true);
});
