# 🤖 Jarvis — A Voice Assistant on the Raspberry Pi 5

A fully offline-capable* voice assistant that runs on a Raspberry Pi 5. Say **"Hey Jarvis"**, ask a question, and it answers out loud through a Bluetooth speaker. It can play music, set timers and alarms, tell you the weather and news, control itself, and answer any question using Google Gemini as its "brain."

> \*Wake-word detection, speech-to-text, and text-to-speech all run **locally** on the Pi. Only the general question-answering uses the internet (Google Gemini). Weather, news, and music also need internet.

---

## ✨ Features

| Category | Say... |
|---|---|
| 🎵 Music | "play [song]" · "stop" |
| ⏰ Timers | "set a timer for 5 minutes" · "remind me to [X] in 10 minutes" |
| ⏰ Alarms | "wake me at 7am" · "set an alarm for 6:30" |
| 🕐 Time | "what time is it?" · "what's the date?" |
| 🌦️ Weather | "what's the weather?" |
| 📰 News | "what's the news?" |
| 🎲 Fun | "flip a coin" · "roll two dice" · "pick a number between 1 and 100" |
| 📝 To-do list | "add milk to my list" · "what's on my list?" · "clear my list" |
| 🔊 Volume | "louder" · "quieter" · "set volume to 50" · "mute" / "unmute" |
| 🤖 Pi stats | "what's your temperature?" · "how much memory are you using?" · "are you overheating?" |
| 🌐 Network | "what's your IP address?" · "is the internet working?" |
| 🗣️ Voice | "say [anything]" · "say that again" · "spell [word]" |
| 😴 Power | "turn off" / "goodnight" (sleep) · "on" / "wake up" |
| 💬 Anything else | Ask any question — Gemini answers |

Keep a conversation going by just talking; say **"Hey Jarvis, new topic"** to make it forget the previous context.

---

## 🛒 Hardware

- **Raspberry Pi 5** (4GB or 8GB)
- **microSD card** (32GB+) *or* a USB drive to boot from
- **USB power supply** (official Pi 5 27W recommended)
- **USB microphone** (any cheap USB mic works)
- **Bluetooth speaker** (or a USB/3.5mm speaker — see notes)
- A **laptop** to set it up (no monitor/keyboard/mouse needed — this is a *headless* setup)

---

## 📝 A note on names

Throughout this guide, **pick your own** username and hostname — you don't have to use mine. Wherever you see:

- `<username>` → replace with the username you chose (e.g. `pi`, `alex`, `steve`…)
- `<hostname>` → replace with the hostname you chose (e.g. `assistant`, `jarvis`, `livingroom-pi`…)
- `<speaker-mac>` → your Bluetooth speaker's address (e.g. `40:EF:4C:E6:51:08`)
- `YOUR_API_KEY_HERE` → your own Gemini API key

If you set username `alex` and hostname `assistant`, then `<username>` = `alex`, your home folder is `/home/alex`, and you connect with `ssh alex@assistant.local`.

---

## 1️⃣ Flash the OS (headless)

1. On your laptop, install **[Raspberry Pi Imager](https://www.raspberrypi.com/software/)**.
2. Insert your SD card (or USB drive).
3. In Imager:
   - **Device:** Raspberry Pi 5
   - **OS:** Raspberry Pi OS (64-bit)
   - **Storage:** your card/drive
4. Click **Next → Edit Settings** and set:
   - ✅ **Set hostname:** `<hostname>` (your choice — e.g. `assistant`)
   - ✅ **Enable SSH** → "Use password authentication"
   - ✅ **Set username and password** (your choice — this is your `<username>`)
   - ✅ **Configure wireless LAN** (your WiFi name + password)
   - ✅ **Set locale** (your timezone)
5. **Write** the image, then put the card/drive into the Pi and power it on.

Give it ~2 minutes to boot the first time.

---

## 2️⃣ Connect over SSH

From your laptop's terminal (PowerShell on Windows):

```bash
ssh <username>@<hostname>.local
```

> If `<hostname>.local` doesn't resolve, find the Pi's IP from your router and use `ssh <username>@192.168.x.x` instead.

**(Optional) Remote access from anywhere:** install [Tailscale](https://tailscale.com/) on both the Pi and your laptop to SSH in from outside your home network:
```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
```

---

## 3️⃣ Install system dependencies

```bash
sudo apt update
sudo apt install -y python3-venv python3-pip git \
    libportaudio2 portaudio19-dev \
    bluez bluez-alsa-utils \
    yt-dlp ffmpeg
```

---

## 4️⃣ Set up Bluetooth audio (headless)

Headless Pis don't run the desktop audio stack, so we use **BlueALSA** to send audio to a Bluetooth speaker.

**a) Pair your speaker** (put the speaker in pairing mode first):

```bash
bluetoothctl
```
Then inside the `bluetoothctl` prompt:
```
power on
scan on          # wait for your speaker to appear, e.g. "Device 40:EF:4C:E6:51:08 JBL Flip"
pair <speaker-mac>
trust <speaker-mac>
connect <speaker-mac>
exit
```
> **Note your speaker's MAC address** — you'll need it below. If you have two Bluetooth controllers, `select` the built-in one before `power on`.

**b) Auto-connect the speaker on boot.** Create the service:

```bash
sudo nano /etc/systemd/system/bt-speaker.service
```
Paste (replace the MAC with yours):
```ini
[Unit]
Description=Connect Bluetooth speaker
After=bluetooth.service
Requires=bluetooth.service

[Service]
Type=oneshot
ExecStart=/usr/bin/bluetoothctl connect <speaker-mac>
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
```
Enable it:
```bash
sudo systemctl enable --now bt-speaker.service
```

---

## 5️⃣ Get a free Gemini API key

1. Go to **[Google AI Studio](https://aistudio.google.com/apikey)**.
2. Create a free API key.
3. On the Pi, save it to a file (replace with your key):

```bash
echo 'GEMINI_API_KEY=YOUR_API_KEY_HERE' > ~/.jarvis.env
```

> 🔒 **Never commit `~/.jarvis.env` to GitHub.** It's already in `.gitignore` below.

---

## 6️⃣ Install Jarvis

```bash
cd ~
git clone https://github.com/agoodboyisaaj-commits/Raspberry-pi-5-Jarvis
cd jarvis-pi

python3 -m venv ~/jarvis-env
source ~/jarvis-env/bin/activate
pip install openwakeword faster-whisper piper-tts google-genai sounddevice numpy
```

**Configure `jarvis.py`** — open it and set these near the top to match your hardware:

```python
SPEAKER_DEVICE = "bluealsa:DEV=<speaker-mac>,PROFILE=a2dp"  # your speaker's MAC
GEMINI_MODEL   = "gemini-3.5-flash-lite"   # fast + free
WHISPER_MODEL  = "base.en"                  # tiny.en = faster, base.en = more accurate
```

**Find your microphone** (note the card number, e.g. `card 2`):
```bash
arecord -l
```
If needed, set the capture device in `~/.asoundrc`:
```
pcm.!default {
    type asym
    playback.pcm "bluealsa"
    capture.pcm "hw:2,0"   # your mic's card number
}
```

**Test it:**
```bash
source ~/jarvis-env/bin/activate
python ~/jarvis-pi/jarvis.py
```
Say **"Hey Jarvis, what time is it?"** — you should hear it answer.

---

## 7️⃣ Run Jarvis automatically on boot

```bash
sudo nano /etc/systemd/system/jarvis.service
```
Paste this, replacing **every** `<username>` with yours:
```ini
[Unit]
Description=Jarvis voice assistant
After=bt-speaker.service network-online.target
Wants=network-online.target

[Service]
User=<username>
WorkingDirectory=/home/<username>/jarvis-pi
EnvironmentFile=/home/<username>/.jarvis.env
ExecStart=/home/<username>/jarvis-env/bin/python /home/<username>/jarvis-pi/jarvis.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```
Enable and start:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now jarvis.service
```

Jarvis now starts automatically whenever the Pi powers on, and greets you when it's ready. 🎉

---

## 🔧 Everyday commands

| Task | Command |
|---|---|
| See what Jarvis is hearing/saying | `journalctl -u jarvis -f` *(Ctrl+C to stop watching)* |
| Restart after editing `jarvis.py` | `sudo systemctl restart jarvis` |
| Stop Jarvis | `sudo systemctl stop jarvis` |
| Check for typos before restarting | `~/jarvis-env/bin/python -m py_compile ~/jarvis-pi/jarvis.py && echo OK` |
| Edit the program | `nano ~/jarvis-pi/jarvis.py` |

---

## 🩹 Troubleshooting

| Problem | Fix |
|---|---|
| **No sound** | Check the speaker is connected: `bluetoothctl info <speaker-mac>`. Re-run `connect`. Confirm `SPEAKER_DEVICE` matches your MAC. |
| **Doesn't hear me** | Check the mic: `arecord -d 3 test.wav && aplay test.wav`. Make sure the capture card in `~/.asoundrc` is right. |
| **Mishears "Hey Jarvis"** | Switch `WHISPER_MODEL` to `base.en` for better accuracy (slower) or `tiny.en` for speed. |
| **Replies are slow** | Use `gemini-3.5-flash-lite` (fast). Avoid the heavier "thinking" models for a voice assistant. |
| **`ModuleNotFoundError`** | Activate the venv first: `source ~/jarvis-env/bin/activate`. |
| **Lost WiFi / can't reconnect** | ⚠️ Never run `airmon-ng check kill` or anything that disables WiFi — you access the Pi over WiFi. Power-cycle to recover. |

---

## 📁 Repo layout

```
jarvis-pi/
├── jarvis.py          # the main program
├── README.md          # this guide
├── .gitignore         # keeps your API key out of git
└── services/          # copies of the systemd service files
    ├── jarvis.service
    └── bt-speaker.service
```

**`.gitignore`:**
```
.jarvis.env
.jarvis_todo.txt
__pycache__/
*.pyc
```

---

## 🧠 How it works

```
🎤 USB mic
   │  (always listening, lightweight)
   ▼
openwakeword ──"Hey Jarvis"?──► faster-whisper (speech → text)
                                      │
                                      ▼
                          Is it a built-in command?
                           ├─ yes → handle on the Pi (timer, weather, music…)
                           └─ no  → Google Gemini (the "brain")
                                      │
                                      ▼
                              piper-tts (text → speech)
                                      │
                                      ▼
                              🔊 Bluetooth speaker
```

- **openwakeword** — detects the "Hey Jarvis" wake word locally (very light on CPU).
- **faster-whisper** — converts your speech to text, offline.
- **piper-tts** — converts Jarvis's replies to natural speech, offline.
- **Google Gemini** — answers open-ended questions (the only part that needs the cloud).

---

## 📜 License

MIT — do whatever you like. Attribution appreciated but not required.

---

## 🙌 Contributing

PRs welcome! Ideas for new voice commands, better wake-word accuracy, or support for other speakers/mics are all appreciated. Add new commands in the `try_feature()` function in `jarvis.py`.
