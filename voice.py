#!/usr/bin/env python3
"""
voice.py — hands-free voice control for StockBot India (offline).

Say a command, StockBot does it and talks back. Everything runs locally:
speech recognition is offline (Vosk), and the voice is macOS's built-in `say`.
No API keys, no cloud, no internet needed after the one-time model download.

    python3 voice.py                 # start listening
    python3 voice.py --list-mics     # show input devices, then pick one
    python3 voice.py --mic 2         # use a specific input device
    python3 voice.py --once "scan"   # run one command without the mic (testing)

Commands it understands (say any of these):
    "scan"            / "run stockbot"  → quick scan (top 100), then a spoken summary
    "full scan"       / "scan everything"→ full NSE scan (~35 min)
    "summary"         / "what's the latest" → speak the last scan's summary (no rescan)
    "open dashboard"  / "show dashboard"→ launch the web dashboard in the browser
    "stop listening"  / "quit"          → exit

First launch downloads a ~40 MB offline speech model into data/vosk-model/ and
macOS will ask for microphone permission — allow it.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import zipfile
from urllib.request import urlretrieve

ROOT = os.path.dirname(os.path.abspath(__file__))
PYTHON = os.path.join(ROOT, "venv", "bin", "python")
if not os.path.exists(PYTHON):
    PYTHON = sys.executable
LAST_SCAN = os.path.join(ROOT, "data", "last_scan.json")
MODEL_DIR = os.path.join(ROOT, "data", "vosk-model")
MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"

SIGNAL_ORDER = ["STRONG BUY", "BUY", "HOLD", "SELL", "STRONG SELL"]

# ---------------------------------------------------------------------------- intents
# Each action maps to the spoken phrases that trigger it. Order matters: more
# specific phrases ("full scan") are checked before general ones ("scan").
INTENTS: list[tuple[str, list[str]]] = [
    ("quit",          ["stop listening", "stop the assistant", "quit", "exit", "goodbye", "shut down"]),
    ("full_scan",     ["full scan", "scan everything", "scan all", "scan the whole market", "complete scan"]),
    ("dashboard",     ["open dashboard", "show dashboard", "open the dashboard", "launch dashboard", "web dashboard"]),
    ("summary",       ["summary", "what's the latest", "latest results", "what's the update", "give me a summary", "tell me the results"]),
    ("scan",          ["scan", "run stockbot", "run stock bot", "scan the market", "start scan", "analyse the market", "analyze the market", "check the market"]),
]


# The recogniser runs in *grammar mode*: it is constrained to only these phrases
# (plus "[unk]" for everything else). This massively improves accuracy on a small
# offline model — random speech becomes [unk] and is ignored. Every word here must
# exist in the model's lexicon, which is why the wake word is heard as "stock bot"
# (the model has no token for "stockbot") and why "computer" is offered as a
# rock-solid alternate wake word.
GRAMMAR = [
    "hey stock bot", "computer",                       # wake words
    "scan", "scan the market", "run stock bot",        # quick scan
    "full scan", "scan everything",                    # full scan
    "summary", "what's the latest", "results",         # speak summary
    "open dashboard", "show dashboard",                # web UI
    "stop listening", "quit",                          # exit
    "[unk]",
]

# Wake phrases that arm the assistant in --wake (always-on) mode. "hey stockbot" is
# heard by the model as "hey stock bot"; "computer" is the most reliable trigger.
WAKE_PHRASES = [
    "hey stock bot", "stock bot", "computer",
    "hey stockbot", "stockbot",   # in case a better model is swapped in later
]


def match_wake(text: str) -> bool:
    """True if the spoken text contains a wake phrase. Pure — unit-testable."""
    t = (text or "").lower().strip()
    return any(p in t for p in WAKE_PHRASES)


def match_intent(text: str) -> str | None:
    """Map recognised speech to an action key. Pure function — unit-testable.

    Returns the action name, or None if nothing matched.
    """
    t = (text or "").lower().strip()
    if not t:
        return None
    for action, phrases in INTENTS:
        if any(p in t for p in phrases):
            return action
    return None


# ---------------------------------------------------------------------------- speech out
def speak(text: str) -> None:
    """Say something out loud via macOS `say` (falls back to printing)."""
    print(f"🔊 {text}")
    try:
        subprocess.run(["say", text], check=False)
    except FileNotFoundError:
        pass  # not macOS — text already printed


# ---------------------------------------------------------------------------- summary
def summarize_last_scan() -> str:
    """A short spoken summary of the most recent scan. Pure read of last_scan.json."""
    if not os.path.exists(LAST_SCAN):
        return "I don't have any scan results yet. Say 'scan' to run one."
    try:
        with open(LAST_SCAN) as fh:
            data = [r for r in json.load(fh) if "error" not in r]
    except (json.JSONDecodeError, OSError):
        return "I couldn't read the last scan file."
    if not data:
        return "The last scan came back empty."

    counts = {s: 0 for s in SIGNAL_ORDER}
    for r in data:
        counts[r.get("signal", "HOLD")] = counts.get(r.get("signal", "HOLD"), 0) + 1
    top = max(data, key=lambda r: r.get("score", 0))

    parts = [f"Latest scan covered {len(data)} stocks."]
    if counts["STRONG BUY"]:
        parts.append(f"{counts['STRONG BUY']} strong buys")
    if counts["BUY"]:
        parts.append(f"{counts['BUY']} buys")
    if counts["SELL"] + counts["STRONG SELL"]:
        parts.append(f"{counts['SELL'] + counts['STRONG SELL']} on the sell side")
    lead = parts[0] + " " + ", ".join(parts[1:]) + "." if len(parts) > 1 else parts[0]
    top_name = top.get("name", top.get("ticker", "")).title()
    return (
        f"{lead} The top pick is {top_name}, "
        f"with a score of {top.get('score', 0):.0f} and a {top.get('signal', '').lower()} signal."
    )


# ---------------------------------------------------------------------------- actions
def do_scan(full: bool = False) -> None:
    """Run a scan in this terminal (you see the live Rich UI), then speak a summary.

    Uses --no-prompt so it runs headless (no budget question blocking it).
    """
    if full:
        speak("Starting a full market scan. This takes a while. I'll tell you when it's done.")
        cmd = [PYTHON, os.path.join(ROOT, "main.py"), "--all", "--no-prompt"]
    else:
        speak("Running a quick scan of the top 100 stocks. One moment.")
        cmd = [PYTHON, os.path.join(ROOT, "main.py"), "--top", "100", "--no-prompt"]

    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode == 0:
        speak("Scan complete. " + summarize_last_scan())
    else:
        speak("The scan ran into a problem. Check the terminal for details.")


def do_dashboard() -> None:
    """Launch the web dashboard in the background and open the browser."""
    speak("Opening the dashboard in your browser.")
    subprocess.Popen(
        [PYTHON, "-m", "streamlit", "run", os.path.join(ROOT, "web", "app.py")],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


SERVICE_LABEL = "com.stockbot.voice"


def _stop_service() -> None:
    """If we're the autostart service, tell launchd to stop us so KeepAlive doesn't
    respawn the process. No-op when voice.py was launched by hand. The service is
    still installed, so it comes back at the next login (or `voice_service.sh start`)."""
    if not os.environ.get("STOCKBOT_SERVICE"):
        return
    subprocess.run(
        ["launchctl", "bootout", f"gui/{os.getuid()}/{SERVICE_LABEL}"],
        check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def dispatch(action: str | None) -> bool:
    """Run the action. Returns False if the assistant should stop listening."""
    if action == "quit":
        speak("Shutting down. Say it again from the menu bar or a terminal to restart me. Goodbye.")
        _stop_service()   # actually turn the always-on service off (no auto-restart)
        return False
    if action == "full_scan":
        do_scan(full=True)
    elif action == "scan":
        do_scan(full=False)
    elif action == "summary":
        speak(summarize_last_scan())
    elif action == "dashboard":
        do_dashboard()
    else:
        speak("Sorry, I didn't catch a command. Try: scan, summary, or open dashboard.")
    return True


# ---------------------------------------------------------------------------- model + mic
def ensure_model() -> str:
    """Make sure the offline speech model is present; download it once if not."""
    # the zip unpacks to a versioned folder — find any model dir inside MODEL_DIR
    if os.path.isdir(MODEL_DIR):
        for name in os.listdir(MODEL_DIR):
            sub = os.path.join(MODEL_DIR, name)
            if os.path.isdir(sub) and os.path.exists(os.path.join(sub, "am")):
                return sub
    os.makedirs(MODEL_DIR, exist_ok=True)
    print("First run: downloading the offline speech model (~40 MB)…")
    zip_path = os.path.join(MODEL_DIR, "model.zip")
    urlretrieve(MODEL_URL, zip_path)
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(MODEL_DIR)
    os.remove(zip_path)
    for name in os.listdir(MODEL_DIR):
        sub = os.path.join(MODEL_DIR, name)
        if os.path.isdir(sub) and os.path.exists(os.path.join(sub, "am")):
            print("Speech model ready.")
            return sub
    raise RuntimeError("Speech model download failed — could not find model files.")


def list_mics() -> None:
    import sounddevice as sd

    print("\nInput devices (use the number with --mic N):\n")
    for i, dev in enumerate(sd.query_devices()):
        if dev["max_input_channels"] > 0:
            print(f"  {i}: {dev['name']}")
    print()


def listen_loop(mic: int | None, wake: bool = False, wake_timeout: float = 8.0) -> None:
    """Listen and act on commands.

    If `wake` is True (always-on mode), the assistant stays dormant until it hears
    a wake phrase ("Hey StockBot"), then listens for ONE command for `wake_timeout`
    seconds before going back to sleep. This stops random words from triggering
    actions when it runs all day. If `wake` is False, every command fires directly.
    """
    import queue
    import time

    import sounddevice as sd
    from vosk import KaldiRecognizer, Model, SetLogLevel

    SetLogLevel(-1)  # silence vosk's internal logging
    model = Model(ensure_model())

    samplerate = 16000
    if mic is not None:
        samplerate = int(sd.query_devices(mic, "input")["default_samplerate"])
    # grammar mode — constrain recognition to our command phrases for accuracy
    rec = KaldiRecognizer(model, samplerate, json.dumps(GRAMMAR))
    q: "queue.Queue[bytes]" = queue.Queue()

    def callback(indata, frames, time_, status):  # noqa: ARG001
        q.put(bytes(indata))

    armed = not wake          # without a wake word, we're always armed
    deadline: float | None = None

    if wake:
        speak('Always on. Say "Hey StockBot" to wake me.')
    else:
        speak("Voice control ready. Say scan, summary, or open dashboard.")

    with sd.RawInputStream(samplerate=samplerate, blocksize=8000, device=mic,
                           dtype="int16", channels=1, callback=callback):
        print("\n🎙️  Listening…  (Ctrl+C or say 'quit' to stop)\n")
        while True:
            try:
                chunk = q.get(timeout=0.3)
            except queue.Empty:
                # in wake mode, fall back to sleep if the command window expired
                if wake and armed and deadline and time.time() > deadline:
                    armed, deadline = False, None
                    print("   … going back to sleep")
                continue

            if not rec.AcceptWaveform(chunk):
                continue
            text = json.loads(rec.Result()).get("text", "")
            if not text:
                continue
            print(f"   heard: “{text}”")

            # Dormant: only a wake phrase can arm us.
            if wake and not armed:
                if match_wake(text):
                    armed, deadline = True, time.time() + wake_timeout
                    speak("Yes?")
                    with q.mutex:
                        q.queue.clear()
                continue

            # Armed: interpret as a command.
            action = match_intent(text)
            if action:
                if not dispatch(action):
                    break
                if wake:                       # one command per wake, then sleep
                    armed, deadline = False, None
            # drain audio captured while we were busy so it isn't replayed
            with q.mutex:
                q.queue.clear()


# ---------------------------------------------------------------------------- cli
def main() -> None:
    ap = argparse.ArgumentParser(description="Offline voice control for StockBot India")
    ap.add_argument("--list-mics", action="store_true", help="List input devices and exit")
    ap.add_argument("--mic", type=int, default=None, help="Input device number (see --list-mics)")
    ap.add_argument("--wake", action="store_true",
                    help='Always-on mode: stay dormant until you say "Hey StockBot", '
                         "then listen for one command. Use this for autostart.")
    ap.add_argument("--wake-timeout", type=float, default=8.0,
                    help="Seconds to listen for a command after the wake word (default: 8)")
    ap.add_argument("--once", type=str, default=None,
                    help="Run one command from text (no mic), e.g. --once 'summary'")
    args = ap.parse_args()

    if args.list_mics:
        list_mics()
        return
    if args.once is not None:
        dispatch(match_intent(args.once))
        return
    try:
        listen_loop(args.mic, wake=args.wake, wake_timeout=args.wake_timeout)
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
