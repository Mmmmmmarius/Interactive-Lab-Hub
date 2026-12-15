# Harangue

**Hanle Gu · INFO 5345 · Interactive Device Design · Fall 2026**

**Prototype demo (3:19)** · [Timestamps and testing](#5-video-and-testing-with-people) · [Download MP4](https://raw.githubusercontent.com/Mmmmmmarius/Interactive-Lab-Hub/Fall2026/Final%20Project/media/harangue-demo.mp4) · [All six labs](../README.md)

https://github.com/user-attachments/assets/100f6fc6-75ca-4d6e-aac9-4fb0f6ff417b

[Try the offline demo](harangue-next/README.md#try-it-without-a-pi) · [Build the device](#4-archive-and-reproduction) · [Print the case](hardware/README.md) · [Testing protocol](testing/protocol.md)

## 1. Concept

I use Muse, an always-on AI assistant, to keep track of everyday tasks. I appreciate being reminded about things I might otherwise forget. What frustrates me is how long those reminders can outlast the plans behind them. I might ask Muse to help me plan a trip and look for flights, then decide a few days later to cancel. Unless I specifically remember to tell Muse, it keeps nudging me to book a flight I no longer need.

I realized that I share changes like this in everyday conversations with friends, classmates, and family. I might mention over lunch that the trip is off, but it rarely occurs to me to open a separate chat just to tell Muse the same thing. My goal with Harangue is to help an assistant stay up to date without making me repeat myself. With everyone’s consent, Harangue would use on-device speech recognition to transcribe conversations and a small local language model to flag relevant moments. A more capable model would then turn those moments into updates I could review before sharing them with my assistant.

![The working prototype on its rubber base. The two buttons sit to the left of the screen and the USB microphone plugs into the far right.](images/prototype.jpg)

*The prototype I measured for the enclosure. The tape shows the long edge of the assembly, including the protruding microphone.*

### Project plan

I wanted to build on what I learned about speech recognition and local language models in Labs 3 and 4. I planned to mount a Raspberry Pi in a 3D-printed case on the back of my laptop and power it over USB-C. I already carry the laptop, and the person across from me would be able to see whether the microphone was on.

I started with a Raspberry Pi 5, a Mini PiTFT and a USB microphone I already had. The two buttons let me mute the microphone or mark a moment without opening the laptop. I could leave the decision about what to remember until the next morning, when I could check the words in private.

The build changed after I tested it. The Pi handles bilingual speech recognition, and my computer runs the language model overnight. I used the device on a desk while developing the case. Laptop mounting and all-day power from the laptop still need testing.

| Period | Planned work | Fallback |
| --- | --- | --- |
| Nov 9–11 | Define the interaction, identify parts and plan the build | Keep the device usable on a desk if the laptop mount takes longer. |
| Nov 12–18 | Get continuous transcription and physical mute working on the Pi | Try a smaller recognizer and measure the cost of short utterances. |
| Nov 19–30 | Connect the transcript to a review page and prototype the enclosure | Queue completed days on the Pi when the computer is unavailable. |
| Dec 1–7 | Exercise the controls with people, revise the case and prepare the live demonstration | Show the live transcript separately if the overnight system is unavailable. |
| Dec 8–14 | Consolidate the documentation, reproducible examples and individual course deliverables | Keep voice identification and automatic scene labeling out of the core build. |

### Enclosure concept drafts in OpenSCAD

I used 3D models in place of hand-drawn sketches for the enclosure. I measured my Pi 5 with the rubber base, display and USB microphone in place, then made both models below in OpenSCAD with help from Codex.

I wanted someone sitting across the table to see whether Harangue was listening and to be able to reach the mute button.

**Draft 1 · A two-piece shell**

The first draft keeps the Pi on its rubber base. The tray supports the edges of the base, and the lid slips over the tray. I left the display opening wide enough to reach both buttons from the side. The cutout at the opposite corner leaves the microphone exposed.

![First OpenSCAD enclosure draft with the lid lifted off the tray on the left and the two parts assembled on the right](images/enclosure-v1.png)

[First print in OpenSCAD](hardware/v1/harangue_shell.scad) · [Tray](hardware/v1/tray.stl) · [Lid](hardware/v1/lid.stl)

**Draft 2 · A lid that locks in place**

The Pi had too much room to move inside the first print. In the second model, stops under the lid press against the rubber base. Two orange keys slide over short rails so I can secure the lid and still take it off without tools. I checked this version in OpenSCAD. I still need to test the fit in a physical print.

![Second OpenSCAD enclosure draft showing both orange keys installed on the left and the four parts separated on the right](images/enclosure.png)

[Slide-lock model in OpenSCAD](hardware/harangue_lock_v2.scad) · [Printable parts](hardware/stl/) · [Assembly guide](hardware/README.md)

## 2. Functioning project

The prototype lets me capture a conversation, review a suggested update and save it to a private file that an assistant can read. 

### Interactions:
1. Press button A to listen. The green screen shows the microphone state, sound level and amount of speech captured. 
2. Press button B as a conversation gets interesting. The device records a timestamp and briefly confirms the mark. The processor can use the preceding two minutes and the following 30 seconds as context.
3. Hold B to put the device to sleep. Putting it to sleep while listening can schedule a morning restart.

![Rendered states for listening, muted, sleeping, pending microphone changes, review and overnight status](images/panel-states.png)

### What runs where

```mermaid
flowchart TD
    U[USB microphone] --> V[Voice activity detection]
    V --> S[SenseVoice on Pi]
    S --> T[Timestamped local text]
    B[Button B] --> T
    A[Button A] --> M[Microphone control]
    M --> U
    M --> D[Mini PiTFT status]
    T --> L[Live transcript]
    T --> R[Read closed day]
    R --> C[Check cited lines]
    C --> H[Daily digest]
    H --> K[Keep or undo]
    K --> F[Optional private memory file]
```


The live view starts with an empty page. Only utterances that begin after the page opens appear. New lines arrive after a pause and local recognition. This lets me show the device in class without displaying a previous conversation.

![Live view showing fictional English and Chinese lines with the microphone disabled](images/sample-live.png)

The night reader proposes notes with line references. The program retrieves the words from the original lines. A second model pass checks each proposal against its cited evidence. The digest selects up to three priorities and lets me filter by time, type and review state. A claim can be worth checking without qualifying as a priority.

![Daily digest with a fictional hardware project and its supporting notes](images/sample-digest.png)

*The screenshot uses a fictional bilingual day processed on Windows. The single automatic save is confined to a test folder.*

In my tests on Windows the same local model made both passes. The archive includes a Pi-side job runner. Remote processing requires explicit opt-in and sends eligible text and selected context to the chosen service. Memory export is off by default. Optional automatic saves require a hardware mark, a supported observation and a phrase approved in advance. Harangue cannot schedule a reminder or send a message.

## 3. Documentation of design process

### From an English chatterbox to a bilingual listener

The first participant in [Lab 3](https://github.com/Mmmmmmarius/Interactive-Lab-Hub/blob/Fall2026/Lab%203/README.md#what-worked-well-about-the-system-and-what-didnt) wanted the chatterbox to support more languages. At the time, I looked into a voice that could speak both Chinese and English. When I reused the audio setup for Harangue, I found the same limitation on the listening side. The `base.en` model I was running with faster-whisper could only transcribe English.

I used the Mini PiTFT and buttons I had tried in [Lab 4](https://github.com/Mmmmmmarius/Interactive-Lab-Hub/blob/Fall2026/Lab%204/README.md#attempting-the-tft-display-and-start-button) to show and control the microphone state. To handle both Chinese and English, I kept Silero for speech detection and tried replacing Whisper with SenseVoice Small.

On one day, my average utterance lasted just 2.6 seconds. I wanted to know how long I would wait for a line to appear after each pause. I tested both models on the same Pi 5 without a fan.

| Test | Whisper base.en | SenseVoice Small |
| --- | ---: | ---: |
| Time to decode 2.5 seconds of speech, excluding the pause | 1.63 s | 0.13 s |
| Peak temperature in a separate continuous speech test | 73.3 °C | 67.8 °C |
| Word errors across four synthetic English clips | 0 | 2 |

SenseVoice correctly transcribed the Mandarin and English samples supplied with the model. I chose it for the shorter wait and bilingual support despite the two English errors.

### When the screen went black

Next I tried running Qwen3.5 4B on the Pi to pick out important moments. About six minutes into a continuous four-core test, the screen went black. The logs showed an unexpected reset. The Pi eventually sat with only the red light on until I pressed the power button.

The processor had been throttling at 84–87 °C. I had no voltage readings for that run, so I couldn't tell whether heat, power delivery or both contributed to the reset.

I let the Pi cool to 65 °C and tried again with two cores. In 36 seconds it reached 84 °C. The test script stopped Qwen before it finished one sample. I kept transcription on the Pi and moved the overnight analysis to my computer.

### A case that fit but didn't hold the Pi still

At MakerLAB, my file was sliced for a Bambu X1C, but the available printer was an X2D. I resliced the [same tray and lid](hardware/v1/) for the X2D.

I had allowed 26 mm of internal height for the assembled device. When I put the Pi in the first print, there was too much room inside to hold it securely. In the [second design](#enclosure-concept-drafts-in-openscad), I added stops inside the lid to hold the rubber base down without pressing on the board. Two sliding keys keep the lid attached to the tray. I checked the geometry digitally. The fit and temperature with the lid on still need a physical test.

### Comparing Codex and Qwen on the same transcript

I gave Codex and Qwen the same 120 lines from one day of transcription. An earlier Codex review had identified seven project topics. I counted a topic as complete if I could understand the main point from the note alone. A note that kept the time of an event but lost what was supposed to happen counted as partial.

| Workflow | Codex | Local Qwen3.5 4B |
| --- | --- | --- |
| Early version requiring exact quotes from individual lines | No complete topics | No complete topics |
| Revised version using line numbers to retrieve the original words | All seven topics recovered | One complete, three partial and three missed |

The way I passed the text to the model mattered. A single explanation often spanned several lines. In the early Codex run, only six groups of evidence made it through the first filter. The second pass discarded all six.

In the revised runs, both models received the same calendar excerpts. Codex read the full day with three additional project notes. Qwen needed two batches to fit its context window. Its second pass marked all 13 notes as supported, yet each cited only one line and none qualified as a dashboard priority. Since Codex helped define the seven topics and had more context, these results compare the two workflows on one day. I would need a separate reference list and identical inputs to isolate the effect of model choice.

#### What happened to the flight reminder

I tested the opening example separately with [fictional conversations](testing/replay_travel.py) and local Qwen. Each trial began with “I'm going to Boston in June. I need to look for flights.”

| Update at lunch | What appeared in the digest |
| --- | --- |
| “I might cancel my June trip to Boston.” | The digest was empty. Even the morning task was missing. |
| “I've canceled my June trip to Boston. I don't need to look for flights anymore.” | The cancellation appeared and the flight search disappeared. |
| “My friend canceled her June trip to Boston. I'm still going.” | One note combined our plans. |

When I saved the flight search and canceled the next day, the new digest was empty. The old task stayed until I clicked **Undo**. The review screen needs to show the saved task beside the new quote so I can check which plan changed.

*I used Codex to check the test records and help write this section.*

## 4. Archive and reproduction

| Component | Files and connections |
| --- | --- |
| Raspberry Pi 5, 8 GB, rubber base | USB-C power. [Setup and dependencies](harangue-next/README.md) |
| Adafruit 1.14-inch Mini PiTFT | GPIO header, SPI display. Chip select on GPIO 5, data/command on 25, backlight on 22, buttons A and B on 23 and 24. [Display driver and controls](harangue-next/pi/screen.py) |
| USB microphone | Plugs into a USB-A port. [Capture and local recognition](harangue-next/pi/listener.py) |
| Printable case | [Two-piece first print](hardware/v1/), [slide-lock source](hardware/harangue_lock_v2.scad), [printable parts](hardware/stl/) and [fit sequence](hardware/README.md) |
| Review software | [Night runner](harangue-next/pi/night.py), [source checks](harangue-next/pc/whole_contract.py), [dashboard](harangue-next/pi/templates/dashboard.html) and [private memory writer](harangue-next/pi/bridge.py) |
| Verification | [Automated tests](harangue-next/tests/), [local model evaluation](harangue-next/validate_local.py) and [travel replay](testing/replay_travel.py) |

To try the interaction without a Pi, start in the `Final Project` folder with Python 3.11 or later. These commands use a macOS or Linux shell. The [software guide](harangue-next/README.md#try-it-without-a-pi) includes Windows instructions.

```sh
cd harangue-next
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python demo.py
```

Open [the local sample](http://127.0.0.1:7816/). Choose a highlight, expand its source, then undo the sample save. The demo uses a temporary folder and fixed model responses. It leaves the microphone off. Stop it with Ctrl+C. For a quick check without the web page, run `python demo.py --check`.

To rerun the [flight example](#what-happened-to-the-flight-reminder), start Ollama locally with `qwen3.5:4b` installed. From the same `harangue-next` directory, run `python ../testing/replay_travel.py`. Compare `suggestions`, `saved` and `after_undo`. Model output can vary.

For a hardware build, follow the [Pi setup instructions](harangue-next/README.md#first-use-on-the-pi). The archive omits model weights, private settings, participant recordings and personal transcripts. Start with the device on a desk and verify mute before testing it with anyone.

## 5. Video and testing with people

I tested the controls myself with the Pi in front of my laptop so you can see both screens respond to the same button press.

| Time | What to look for |
| --- | --- |
| 0:46 | I press A to mute the microphone, press it again to resume listening, then tap B to mark a moment. |
| 1:57 | I switch from English to Mandarin and count aloud. The transcript shows Chinese characters followed by the digits 123456. |
| 2:10 | I mute the microphone, then hold B until the screen changes from **Muted** to **Sleeping**. |
| 2:29 | I open the daily digest. It uses sample data so I can show the review screen without sharing private conversations. |

I mention Whisper in the video. I used it in an earlier build. The [current Pi configuration](harangue-next/pi/config.example.json) uses Silero to detect speech and SenseVoice Small to transcribe it. This demo covers English and Mandarin.

### What happened at the final presentation

When other people tried Harangue at the final presentation on December 7, the USB microphone struggled to pick up their voices over the noise in the room.

I’ve rarely run into this problem in my other tests. I haven’t found a reliable fix with the current microphone. A USB conference microphone was my backup plan from the start. I’d compare the two in the same noisy room, with the speaker at the same distance, to see whether switching microphones helps.

### Test plan and bench results

The [test protocol](testing/protocol.md) asks whether someone can identify the microphone state, stop listening without instructions, mark a passage and recognize an inaccurate suggestion on the review page. It separates consent to participate from permission to record or share footage.

In a bench test on the Pi, a software mute command closed the capture stream. Restoring listening reopened it, and the web page followed both changes. A separate test used synthesized speech to check recognition on the Pi and the keep-and-withdraw sequence across devices. These tests establish device behavior. They do not measure whether a new user can understand the controls.

For the next test, I plan to ask someone to find the saved flight reminder, check the original quote and withdraw the outdated task. I’ll compare what they expect to find with what the file actually contains, revise the design and repeat the test.

## AI use

OpenAI Codex adapted the OpenSCAD geometry to my hardware, helped develop the slide locks, generated the CAD views and checked the printable parts. Codex also helped describe the two models, compress and embed the video, and check the timestamps. I used it to translate my observations from the final presentation into English.
Claude Code also helped turn the project plan into a build schedule, worked on the original capture and review software and benchmarks, and drafted the initial documentation. 
