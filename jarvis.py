#!/usr/bin/env python3
"""
Jarvis - a voice assistant for Raspberry Pi 5, powered by Google Gemini (free).

How to talk to it:
    "Hey Jarvis, what's the tallest mountain?"     -> asks in one breath
    "Hey Jarvis, how tall is it?"                   -> remembers the conversation
    "Hey Jarvis, new topic"                         -> wipes memory, starts fresh
    "Hey Jarvis, new topic, tell me a joke"         -> wipes memory and asks right away

Setup (inside your venv):
    pip install openwakeword faster-whisper piper-tts sounddevice numpy google-genai
    export GEMINI_API_KEY="your-key-here"
    Download a Piper voice (.onnx + .onnx.json) next to this file.
Run:
    python jarvis.py        (Ctrl+C to quit)
"""

import collections
import os
import re
import subprocess
import sys
import wave

import numpy as np
import sounddevice as sd

# Show print() output immediately in `journalctl` instead of buffering it.
try:
    sys.stdout.reconfigure(line_buffering=True)
    sys.stderr.reconfigure(line_buffering=True)
except Exception:
    pass

# ----------------------------- Settings ---------------------------------
GEMINI_MODEL = "gemini-3.5-flash-lite"  # free + fast; change if the name ever errors
# How Jarvis plays audio. The Bluetooth speaker via bluez-alsa. Set to "" to use the system default.
SPEAKER_DEVICE = "bluealsa:DEV=40:EF:4C:E6:51:08,PROFILE=a2dp"
WHISPER_MODEL = "base.en"               # "tiny.en" = faster, "base.en" = more accurate
PIPER_VOICE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "en_GB-alan-medium.onnx")
WAKE_THRESHOLD = 0.5                    # raise if it wakes by accident, lower if it misses you
SILENCE_RMS = 1200                      # mic loudness counted as "talking"; adjust for your mic
SILENCE_SECONDS = 0.5                   # pause length that ends your question (lower = snappier)
WAIT_FOR_QUESTION_SECONDS = 4           # how long it waits if you pause after "Hey Jarvis"
MAX_RECORD_SECONDS = 8

SAMPLE_RATE = 16000
FRAME = 1280                            # 80 ms frames, what openWakeWord expects
PREROLL_FRAMES = 12                     # ~1 s of audio kept from just before the wake word fires

SYSTEM_PROMPT = (
    "You are Jarvis, a voice assistant running on a Raspberry Pi. "
    "Everything you write is read aloud, so reply in 1-3 short spoken sentences. "
    "No markdown, lists, emoji or code. Be helpful, calm and a little witty, "
    "like a polite British butler. Treat follow-up questions as part of the same "
    "conversation until the user starts a new topic."
)

# Whisper sometimes mishears the name, so accept a few spellings.
WAKE_TEXT = re.compile(
    r"^\W*((hey|hi|okay|ok|a)\W+)?(jarvis|javis|jervis|jarvi|travis|drivers?|jarvez)\b\W*", re.I)
NEW_TOPIC = re.compile(r"^\W*new\W+(topic|subject|conversation)\b\W*", re.I)
# Music commands
PLAY = re.compile(r"^\W*(play|put on)\b\W*(.*)", re.I)
STOP_MUSIC = re.compile(r"^\W*(stop|pause|quiet|silence|shut up)\b", re.I)

# ----------------------------- Loading ----------------------------------
print("Loading models, one moment...")

import openwakeword
from openwakeword.model import Model as WakeModel
# This openwakeword version wants the model file path directly; find it in the package.
_oww_models = os.path.join(os.path.dirname(openwakeword.__file__), "resources", "models")
_hey_jarvis = os.path.join(_oww_models, "hey_jarvis_v0.1.onnx")
if not os.path.exists(_hey_jarvis):
    sys.exit(f"Wake-word model not found at {_hey_jarvis}")
wake = WakeModel(wakeword_model_paths=[_hey_jarvis])

from faster_whisper import WhisperModel
stt = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8", cpu_threads=4)

from piper import PiperVoice
if not os.path.exists(PIPER_VOICE):
    sys.exit(f"Piper voice not found: {PIPER_VOICE}\nDownload the .onnx and .onnx.json files first.")
voice = PiperVoice.load(PIPER_VOICE)

from google import genai
from google.genai import types
if not os.environ.get("GEMINI_API_KEY"):
    sys.exit("GEMINI_API_KEY is not set. Run: export GEMINI_API_KEY=\"your-key\"")
gclient = genai.Client(api_key=os.environ["GEMINI_API_KEY"])


def new_chat():
    """A fresh conversation with Gemini, with Jarvis's personality baked in."""
    return gclient.chats.create(
        model=GEMINI_MODEL,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            max_output_tokens=300,
        ),
    )


chat = new_chat()   # kept until you say "Hey Jarvis, new topic"

# ----------------------------- Helpers ----------------------------------
last_answer = ""


def speak(text):
    global last_answer
    text = (text or "").strip()
    if not text:
        return                      # nothing to say -> don't feed aplay an empty file
    last_answer = text
    print(f"Jarvis: {text}")
    path = "/tmp/jarvis_reply.wav"
    with wave.open(path, "wb") as wf:
        if hasattr(voice, "synthesize_wav"):   # piper-tts 1.3+
            voice.synthesize_wav(text, wf)
        else:                                  # older piper-tts
            voice.synthesize(text, wf)
    cmd = ["aplay", "-q"]
    if SPEAKER_DEVICE:
        cmd += ["-D", SPEAKER_DEVICE]
    cmd.append(path)
    subprocess.run(cmd)


# ----------------------------- Music ------------------------------------
import shlex
import signal
music_proc = None


def stop_music():
    """Stop any song that's playing."""
    global music_proc
    if music_proc and music_proc.poll() is None:
        try:
            os.killpg(os.getpgid(music_proc.pid), signal.SIGTERM)
        except Exception:
            pass
    music_proc = None


def play_music(query):
    """Search YouTube for the song and stream its audio to the speaker."""
    global music_proc
    stop_music()
    out = f"-D {shlex.quote(SPEAKER_DEVICE)}" if SPEAKER_DEVICE else ""
    pipeline = (
        f"yt-dlp -f bestaudio --no-playlist -o - {shlex.quote('ytsearch1:' + query)} 2>/dev/null "
        f"| ffmpeg -loglevel quiet -i pipe:0 -f wav -ar 44100 -ac 2 - "
        f"| aplay -q {out}"
    )
    music_proc = subprocess.Popen(pipeline, shell=True, start_new_session=True)


# ----------------------------- Features ---------------------------------
import datetime
import random
import threading
import urllib.request
import json

WEATHER_CODES = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "cloudy",
    45: "foggy", 48: "foggy", 51: "drizzling", 53: "drizzling", 55: "drizzling",
    61: "rainy", 63: "rainy", 65: "pouring", 71: "snowy", 73: "snowy", 75: "snowy",
    80: "showery", 81: "showery", 82: "showery", 95: "stormy", 96: "stormy", 99: "stormy",
}

TIMER = re.compile(r"\btimer\b", re.I)
TIME_AMOUNT = re.compile(r"(\d+)\s*(sec|min|hour)", re.I)
TIME_Q = re.compile(r"\btime is it\b|what('?s| is)?\s+the\s+time\b", re.I)
DATE_Q = re.compile(r"what('?s| is)?\s+(the\s+)?date\b|what day", re.I)
WEATHER_Q = re.compile(r"\bweather\b", re.I)
COIN = re.compile(r"\bflip (a )?coin\b|\bcoin flip\b|\btoss (a )?coin\b", re.I)
DICE = re.compile(r"\broll (a |the )?(dice|die|d6)\b", re.I)
NUMBER = re.compile(r"\bpick a number\b.*?(\d+).*?(\d+)", re.I)
TEMP_Q = re.compile(r"\btemperature\b|how hot are you", re.I)
MC_Q = re.compile(r"\bminecraft\b.*\b(server|on|off|up|running|status|working)\b|is minecraft", re.I)
# Sleep / wake and a few more
SLEEP = re.compile(r"\bturn off\b|\bpower off\b|\bgo to sleep\b|\bgood ?night\b|\bstop listening\b|^\W*(off|sleep)\W*$", re.I)
WAKE = re.compile(r"\bturn on\b|\bpower on\b|\bwake up\b|\bcome back\b|^\W*(on|wake)\W*$", re.I)
REMIND = re.compile(r"\bremind me to\b\s*(.*?)\s*\bin\b\s*(\d+)\s*(sec|min|hour)", re.I)
SAY = re.compile(r"^\W*(say|repeat after me,?)\s+(.+)", re.I)
UPTIME_Q = re.compile(r"\buptime\b|how long have you been (on|running|up)", re.I)
VOL_UP = re.compile(r"\b(louder|volume up|turn it up|turn up the volume)\b", re.I)
VOL_DOWN = re.compile(r"\b(quieter|softer|volume down|turn it down|turn down the volume)\b", re.I)
VOL_SET = re.compile(r"\bvolume\b\D*(\d+)", re.I)
STATS_Q = re.compile(r"\b(memory|ram|cpu|load average|how busy)\b", re.I)
HELP_Q = re.compile(r"\bwhat can you do\b|\blist (your )?commands\b|\bwhat are your commands\b", re.I)
AGAIN = re.compile(r"\b(say that again|repeat that|what did you say|come again)\b", re.I)
SPELL = re.compile(r"\bspell\b\s+(?:the word\s+)?([a-z]+)", re.I)
# --- batch 3 ---
ALARM = re.compile(r"\b(alarm|wake me)\b.*?\b(?:at|for)\b\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", re.I)
COUNTDOWN = re.compile(r"count ?down from (\d+)", re.I)
ADD_TODO = re.compile(r"\badd\b\s+(.*?)\s+to (?:my |the )?(?:list|to-?do)", re.I)
LIST_TODO = re.compile(r"what('?s| is)? on (?:my |the )?(?:list|to-?do)|read (?:my |the )?(?:list|to-?do)", re.I)
CLEAR_TODO = re.compile(r"(clear|empty|delete) (?:my |the )?(?:list|to-?do)", re.I)
NEWS_Q = re.compile(r"\b(news|headlines)\b", re.I)
IP_Q = re.compile(r"\b(ip address|your address|network address)\b", re.I)
NET_Q = re.compile(r"\b(internet working|is the internet|are you online|connected to the internet)\b", re.I)
THROTTLE_Q = re.compile(r"\b(overheat|throttl|too hot|running hot)", re.I)
MUTE = re.compile(r"\bmute\b", re.I)
UNMUTE = re.compile(r"\bunmute\b", re.I)
DICE2 = re.compile(r"\broll\b.*\b(dice|die|d\d+)", re.I)
MORNING = re.compile(r"\bgood morning\b", re.I)
asleep = False
_vol = 80
_premute = 80
TODO_FILE = os.path.expanduser("~/.jarvis_todo.txt")


def set_timer(seconds):
    threading.Timer(seconds, lambda: speak("Time's up.")).start()


def get_weather():
    try:
        loc = json.load(urllib.request.urlopen("http://ip-api.com/json/", timeout=5))
        lat, lon, city = loc["lat"], loc["lon"], loc.get("city", "your area")
        url = (f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
               f"&current=temperature_2m,weather_code&temperature_unit=fahrenheit")
        cur = json.load(urllib.request.urlopen(url, timeout=5))["current"]
        desc = WEATHER_CODES.get(cur["weather_code"], "hard to say")
        return f"It's {round(cur['temperature_2m'])} degrees and {desc} in {city}."
    except Exception as e:
        print("weather error:", e)
        return "I couldn't get the weather just now."


def pi_temp():
    try:
        out = subprocess.check_output(["vcgencmd", "measure_temp"]).decode()
        c = float(out.split("=")[1].split("'")[0])
        return f"My processor is {round(c)} degrees Celsius."
    except Exception:
        return "I couldn't read my temperature."


def minecraft_status():
    r = subprocess.run(["systemctl", "is-active", "minecraft"], capture_output=True, text=True)
    return "The Minecraft server is running." if r.stdout.strip() == "active" else "The Minecraft server is off."


def uptime():
    try:
        with open("/proc/uptime") as f:
            secs = float(f.read().split()[0])
        return f"I've been running for {int(secs // 3600)} hours and {int((secs % 3600) // 60)} minutes."
    except Exception:
        return "I'm not sure how long I've been up."


def _bt_control():
    out = subprocess.run(["amixer", "-D", "bluealsa", "scontrols"], capture_output=True, text=True).stdout
    for line in out.splitlines():
        if "A2DP" in line and "'" in line:
            return line.split("'")[1]
    return None


def set_volume(pct):
    global _vol
    _vol = max(0, min(100, pct))
    ctrl = _bt_control()
    if not ctrl:
        return "I couldn't find the speaker's volume control."
    subprocess.run(["amixer", "-D", "bluealsa", "sset", ctrl, f"{_vol}%"], capture_output=True)
    return f"Volume {_vol} percent."


def pi_stats():
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":")
                info[k] = int(v.strip().split()[0])  # kB
        used = (info["MemTotal"] - info["MemAvailable"]) // 1024
        total = info["MemTotal"] // 1024
        load = os.getloadavg()[0]
        return f"I'm using {used} of {total} megabytes of memory, and my CPU load is {load:.1f}."
    except Exception:
        return "I couldn't read my stats."


def help_text():
    return ("I can play music, set timers, reminders and alarms, tell the time, date, weather and news, "
            "flip a coin, roll dice, pick a number, check my temperature and the Minecraft server, "
            "change my volume, keep a to-do list, go to sleep, and answer any question you ask me.")


def set_alarm(hour, minute, ampm):
    now = datetime.datetime.now()
    if ampm:
        ampm = ampm.lower()
        if ampm == "pm" and hour != 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
    target = now.replace(hour=hour % 24, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += datetime.timedelta(days=1)
    secs = (target - now).total_seconds()
    when = target.strftime("%-I:%M %p")
    threading.Timer(secs, lambda: speak(f"Wake up! It's {when}.")).start()
    return f"Alarm set for {when}."


def todo_add(item):
    with open(TODO_FILE, "a") as f:
        f.write(item.strip() + "\n")
    return f"Added {item.strip()} to your list."


def todo_list():
    try:
        items = [l.strip() for l in open(TODO_FILE) if l.strip()]
    except FileNotFoundError:
        items = []
    if not items:
        return "Your list is empty."
    return "On your list: " + ", ".join(items) + "."


def todo_clear():
    open(TODO_FILE, "w").close()
    return "I cleared your list."


def get_news():
    try:
        xml = urllib.request.urlopen("https://feeds.bbci.co.uk/news/rss.xml", timeout=6).read().decode("utf-8", "ignore")
        titles = re.findall(r"<item>.*?<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", xml, re.S)
        titles = [t.strip() for t in titles if t.strip()][:3]
        return "Here's the news. " + " ... ".join(titles) if titles else "I couldn't find any news."
    except Exception as e:
        print("news error:", e)
        return "I couldn't get the news just now."


def my_ip():
    out = subprocess.run(["hostname", "-I"], capture_output=True, text=True).stdout.split()
    return f"My address is {out[0]}." if out else "I couldn't find my address."


def net_check():
    r = subprocess.run(["ping", "-c", "1", "-W", "2", "8.8.8.8"], capture_output=True)
    return "Yes, the internet is working." if r.returncode == 0 else "No, I can't reach the internet."


def throttle_check():
    out = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True).stdout.strip()
    return "I'm running fine, no throttling." if out.endswith("0x0") else "I've been throttled. I might be too hot or low on power."


def roll_dice(text):
    sides = 6
    msd = re.search(r"\bd(\d+)\b", text, re.I)
    if msd:
        sides = int(msd.group(1))
    n = 1
    for w, v in {"two": 2, "three": 3, "four": 4, "five": 5}.items():
        if w in text.lower():
            n = v
    mn = re.search(r"\b(\d+)\s*(dice|dies|die)", text, re.I)
    if mn:
        n = int(mn.group(1))
    n = max(1, min(n, 10))
    rolls = [random.randint(1, sides) for _ in range(n)]
    if n == 1:
        return f"You rolled a {rolls[0]}."
    return f"You rolled {', '.join(map(str, rolls))}. Total {sum(rolls)}."


def try_feature(text):
    """Built-in commands handled on the Pi. Returns a reply, or None to let Gemini answer."""
    global _premute
    m = REMIND.search(text)
    if m:
        thing, n, unit = m.group(1).strip(), int(m.group(2)), m.group(3).lower()
        secs = n * (3600 if "hour" in unit else 60 if "min" in unit else 1)
        threading.Timer(secs, lambda t=thing: speak(f"Reminder: {t}.")).start()
        return f"Okay, I'll remind you to {thing} in {n} {unit}{'s' if n != 1 else ''}."
    m = SAY.search(text)
    if m:
        return m.group(2)
    if UPTIME_Q.search(text):
        return uptime()
    if AGAIN.search(text):
        return last_answer if last_answer else "I haven't said anything yet."
    if HELP_Q.search(text):
        return help_text()
    if VOL_UP.search(text):
        return set_volume(_vol + 15)
    if VOL_DOWN.search(text):
        return set_volume(_vol - 15)
    m = VOL_SET.search(text)
    if m and "volume" in text.lower():
        return set_volume(int(m.group(1)))
    if STATS_Q.search(text):
        return pi_stats()
    m = SPELL.search(text)
    if m:
        return ", ".join(m.group(1).upper()) + "."
    # --- batch 3 ---
    if MORNING.search(text):
        return "Good morning! It's " + datetime.datetime.now().strftime("%-I:%M %p") + ". " + get_weather()
    m = ALARM.search(text)
    if m:
        return set_alarm(int(m.group(2)), int(m.group(3) or 0), m.group(4))
    m = COUNTDOWN.search(text)
    if m:
        for i in range(min(int(m.group(1)), 20), 0, -1):
            speak(str(i))
        return "Go!"
    m = ADD_TODO.search(text)
    if m:
        return todo_add(m.group(1))
    if LIST_TODO.search(text):
        return todo_list()
    if CLEAR_TODO.search(text):
        return todo_clear()
    if NEWS_Q.search(text):
        return get_news()
    if IP_Q.search(text):
        return my_ip()
    if NET_Q.search(text):
        return net_check()
    if THROTTLE_Q.search(text):
        return throttle_check()
    if UNMUTE.search(text):
        return set_volume(_premute)
    if MUTE.search(text):
        _premute = _vol if _vol > 0 else _premute
        return set_volume(0)
    if TIMER.search(text):
        a = TIME_AMOUNT.search(text)
        if a:
            n, unit = int(a.group(1)), a.group(2).lower()
            secs = n * (3600 if "hour" in unit else 60 if "min" in unit else 1)
            set_timer(secs)
            return f"Timer set for {n} {unit}{'s' if n != 1 else ''}."
        return "How long should I set the timer for?"
    if TIME_Q.search(text):
        return "It's " + datetime.datetime.now().strftime("%-I:%M %p") + "."
    if DATE_Q.search(text):
        return "It's " + datetime.datetime.now().strftime("%A, %B %-d") + "."
    if WEATHER_Q.search(text):
        return get_weather()
    if TEMP_Q.search(text):
        return pi_temp()
    if MC_Q.search(text):
        return minecraft_status()
    if COIN.search(text):
        return random.choice(["Heads.", "Tails."])
    if DICE2.search(text):
        return roll_dice(text)
    m = NUMBER.search(text)
    if m:
        a, b = sorted((int(m.group(1)), int(m.group(2))))
        return f"{random.randint(a, b)}."
    return None


def record_question(stream, preroll):
    """Keep recording straight after the wake word, with no beep or pause,
    so "Hey Jarvis, <question>" works in one breath. Stops when you go quiet."""
    frames = list(preroll)
    silent, heard_speech = 0, False
    max_frames = int(MAX_RECORD_SECONDS * SAMPLE_RATE / FRAME)
    silence_frames = int(SILENCE_SECONDS * SAMPLE_RATE / FRAME)
    wait_frames = int(WAIT_FOR_QUESTION_SECONDS * SAMPLE_RATE / FRAME)
    for _ in range(max_frames):
        data, _ = stream.read(FRAME)
        chunk = data[:, 0].copy()
        frames.append(chunk)
        rms = np.sqrt(np.mean(chunk.astype(np.float32) ** 2))
        if rms > SILENCE_RMS:
            heard_speech, silent = True, 0
        else:
            silent += 1
        if heard_speech and silent >= silence_frames:
            break
        if not heard_speech and silent >= wait_frames:
            break
    return np.concatenate(frames).astype(np.float32) / 32768.0


def transcribe(audio):
    segments, _ = stt.transcribe(
        audio, language="en", beam_size=5,   # higher = more accurate (a little slower)
        vad_filter=True,                     # skip silent parts
        condition_on_previous_text=False,
        without_timestamps=True,
        # nudge the model toward the words it's most likely to hear:
        initial_prompt="Hey Jarvis. Play music, stop, set a timer, "
                       "what's the weather, what time is it, roll a dice, "
                       "pick a number, remind me, turn off, good morning.",
    )
    return " ".join(s.text for s in segments).strip()


def ask_gemini(question):
    try:
        resp = chat.send_message(question)
        return (resp.text or "").strip()
    except Exception as e:
        print(f"Gemini error: {e}")
        return "Sorry, I couldn't reach my brain just now."


def handle(text):
    global chat, asleep
    text = WAKE_TEXT.sub("", text).strip()

    # Sleep / wake. When asleep, Jarvis stays running and listening but
    # ignores everything except the wake command, so it uses almost nothing.
    if asleep:
        if WAKE.search(text):
            asleep = False
            speak("I'm awake.")
        return
    if SLEEP.search(text) and "music" not in text.lower() and "song" not in text.lower():
        stop_music()
        asleep = True
        speak("Going to sleep. Say Hey Jarvis, on, to wake me.")
        return

    if NEW_TOPIC.match(text):
        chat = new_chat()
        text = NEW_TOPIC.sub("", text).strip()
        print("--- memory cleared, new topic ---")
        if not text:
            speak("New topic. I'm all ears.")
            return

    if not text:
        speak("Yes?")
        return

    print(f"You: {text}")

    # Music commands, handled on the Pi (no need to ask Gemini)
    low = text.lower()
    music_playing = music_proc and music_proc.poll() is None
    if music_playing and (STOP_MUSIC.match(text) or ("turn off" in low and "music" in low) or "stop the music" in low):
        stop_music()
        speak("Stopped.")
        return
    m = PLAY.match(text)
    if m and m.group(2).strip():
        song = m.group(2).strip()
        speak(f"Playing {song}.")
        play_music(song)
        return

    # Built-in features (timers, weather, time, dice, Pi stats...)
    reply = try_feature(text)
    if reply is not None:
        speak(reply)
        return

    speak(ask_gemini(text))

# ----------------------------- Main loop --------------------------------
def main():
    print('Ready. Say "Hey Jarvis" followed by your question...')
    try:
        speak("Jarvis online and ready, sir.")   # greeting on boot
    except Exception:
        pass
    preroll = collections.deque(maxlen=PREROLL_FRAMES)
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1,
                        dtype="int16", blocksize=FRAME) as stream:
        while True:
            data, _ = stream.read(FRAME)
            chunk = data[:, 0].copy()
            preroll.append(chunk)
            scores = wake.predict(chunk)
            if max(scores.values()) < WAKE_THRESHOLD:
                continue

            print("(listening)")
            audio = record_question(stream, preroll)
            stream.stop()

            text = transcribe(audio)
            if text:
                handle(text)

            preroll.clear()
            if hasattr(wake, "reset"):
                wake.reset()
            stream.start()
            print('Ready. ("Hey Jarvis, new topic" to reset memory)')


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nGoodbye.")
