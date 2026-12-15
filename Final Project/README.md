# Harangue

**Hanle Gu · INFO 5345 · Interactive Device Design · Fall 2026**

I use Muse, an always-on AI assistant, to keep track of everyday tasks. I appreciate being reminded about things I might otherwise forget. What frustrates me is how long those reminders can outlast the plans behind them. I might ask Muse to help me plan a trip and look for flights, then decide a few days later to cancel. Unless I specifically remember to tell Muse, it keeps nudging me to book a flight I no longer need.

I realized that I share changes like this in everyday conversations with friends, classmates, and family. I might mention over lunch that the trip is off, but it rarely occurs to me to open a separate chat just to tell Muse the same thing. My goal with Harangue is to help an assistant stay up to date without making me repeat myself. With everyone’s consent, Harangue would use on-device speech recognition to transcribe conversations and a small local language model to flag relevant moments. A more capable model would then turn those moments into updates I could review before sharing them with my assistant.

![The working prototype on its rubber base. The two buttons sit to the left of the screen and the USB microphone plugs into the far right.](images/prototype.jpg)

*The prototype I measured for the enclosure. The tape shows the long edge of the assembly, including the protruding microphone.*

[Try the offline demo](harangue-next/README.md#try-it-without-a-pi) · [Build the device](#4-archive-and-reproduction) · [Print the case](hardware/README.md) · [Testing protocol](testing/protocol.md)

## 1. Concept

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

I wanted anyone across the table to see whether Harangue was listening and be able to reach the mute button. I measured my Pi 5 with the rubber base, display and USB microphone in place. I used those measurements to develop two enclosure drafts in OpenSCAD with AI assistance.

**Draft 1 · A two-piece shell**

The first draft keeps the Pi on its rubber base. The tray supports the edges of the base, and the lid slips over the tray. I left the display opening wide enough to reach both buttons from the side. The cutout at the opposite corner leaves the microphone exposed.

![First OpenSCAD enclosure draft with the lid lifted off the tray on the left and the two parts assembled on the right](images/enclosure-v1.png)

[First print in OpenSCAD](hardware/v1/harangue_shell.scad) · [Tray](hardware/v1/tray.stl) · [Lid](hardware/v1/lid.stl)

**Draft 2 · A lid that locks in place**

I wanted to secure the lid without adding screws and still be able to take the Pi out. The second draft adds two short rails. An orange key slides over each rail to hold the tray and lid together. The keys secure the enclosure itself. Mounting it on the laptop remains a separate step.

![Second OpenSCAD enclosure draft showing both orange keys installed on the left and the four parts separated on the right](images/enclosure.png)

[Slide-lock model in OpenSCAD](hardware/harangue_lock_v2.scad) · [Printable parts](hardware/stl/) · [Assembly guide](hardware/README.md)

## 2. Functioning project

The prototype lets me capture a conversation, review a suggested update and save it to a private file that an assistant can read. I tested this handoff in a sandbox. Connecting Muse and changing an existing reminder still require a separate integration.

### A conversation, a button press and a note

1. **Start with consent.** The first boot is muted. Press A to listen. The green screen shows the microphone state, sound level and amount of speech captured. English and Chinese share one transcript.
2. **Mark a moment.** Press B as a conversation gets interesting. The device records a timestamp and briefly confirms the mark. The processor can use the preceding two minutes and the following 30 seconds as context.
3. **Mute and verify.** Press A again. The interface continues to report an open microphone until the listener confirms it has closed. If the listener stops reporting, the screen says the microphone state is unknown.
4. **Finish the session.** After muting, hold B to put the device to sleep. Putting it to sleep while listening can schedule a morning restart.
5. **Review the day.** Open the daily digest, choose a note and expand its source. Keep or drop the note. Undo withdraws a saved note from the managed file. An assistant that already copied the note may still have it.

![Rendered states for listening, muted, sleeping, pending microphone changes, review and overnight status](images/panel-states.png)

*Software renders at the display's native 240 × 135 resolution. The revised status and review screens have been tested in software. The photograph above shows the hardware.*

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

Speech samples stay in memory during recognition. The Pi stores text and timestamps. It cannot reliably identify who is speaking. A statement from someone nearby can enter the transcript, which is why consent, visible status and a physical way to stop capture matter.

The live view starts with an empty page. Only utterances that begin after the page opens appear. New lines arrive after a pause and local recognition. This lets me show the device in class without displaying a previous conversation.

![Live view showing fictional English and Chinese lines with the microphone disabled](images/sample-live.png)

The night reader proposes notes with line references. The program retrieves the words from the original lines. A second model pass checks each proposal against its cited evidence. The digest selects up to three priorities and lets me filter by time, type and review state. A claim can be worth checking without qualifying as a priority.

![Daily digest with a fictional hardware project and its supporting notes](images/sample-digest.png)

*The screenshot uses a fictional bilingual day processed on Windows. The single automatic save is confined to a test folder.*

In my tests on Windows the same local model made both passes. The archive includes a Pi-side job runner. Remote processing requires explicit opt-in and sends eligible text and selected context to the chosen service. Memory export is off by default. Optional automatic saves require a hardware mark, a supported observation and a phrase approved in advance. Harangue cannot schedule a reminder or send a message.

## 3. Documentation of design process

### From the physical prototype to the enclosure

The [measurement photo](images/prototype.jpg) shows why the microphone needs its own opening. It extends beyond the board, and the display sits above the GPIO header. The [two CAD drafts](#enclosure-concept-drafts-in-openscad) document how the enclosure developed around those constraints. My original classroom sketches and handwritten notes are not included here.

### What changed during the build

| Test or observation | Revision |
| --- | --- |
| On the first evening, the screen switched to sleep 17 seconds after I pressed Listen. It treated a missing last-speech timestamp as a long silence. | Start the quiet interval when listening begins. A person who turns it on late at night gets the full interval. |
| My short remarks took almost as long to decode as they took to say. The original English recognizer also missed the Chinese half of my day. | Switch to SenseVoice Small. Keep the original recognizer as a comparison and an optional fallback. |
| The button could request mute before the microphone had actually closed. | Separate the requested mode from the microphone heartbeat. Show the transition and discard queued speech on mute. |
| Showing a running transcript could reveal what happened before someone walked up. | Give the live view its own start time and keep the archive separate. |
| Very short recognition fragments sometimes came back in the wrong language. | Retry out-of-set detections in English and Chinese. Use a longer pause before splitting an utterance. |
| Short, clean test sentences produced useful notes. Continuous explanations could still turn into a string of incomplete sentences. | Keep the original lines attached, distinguish ideas from observations and make every decision reversible. Grouping adjacent lines helped recover context in a separate experiment, but also introduced factual errors. The archive retains the tested default. |

### Measurements that changed the architecture

I compared the recognizers on the same Pi. For the short-utterance test I measured the time spent decoding 2.5 seconds of speech. The thermal measurements came from a separate continuous-speech test.

| Pi measurement | faster-whisper base.en | SenseVoice Small |
| --- | ---: | ---: |
| Decode time per 2.5-second remark | 1.63 s | 0.13 s |
| Peak temperature during continuous speech | 73.3 °C | 67.8 °C |

The faster model made two word errors in the short English comparison where Whisper made none. Its speed and bilingual support were more useful for this interaction. Decode time excludes the pause before the recognizer starts.

A separate two-core trial of the 4B language model on the uncooled Pi reached 84 °C in about 36 seconds and stopped before it completed a sample. That result is why my tested configuration gives the Pi the listening job and runs the larger model on the computer.

### The first print

I confirmed that the assembly needed 26 mm of internal height. Both [enclosure drafts](#enclosure-concept-drafts-in-openscad) preserve that clearance and the six ventilation slots above the processor. I started the first print at MakerLAB using the two-piece design. The slide-lock version has been checked digitally. I still need to test the fit and temperature during an extended run with the lid on.

### What happened to the flight reminder

I tested the travel example with fictional text and a local Qwen model on Windows. Each trial began with “I'm going to Boston in June. I need to look for flights.” I varied the lunch conversation and checked the digest and the saved notes.

| Update at lunch | What the software returned |
| --- | --- |
| “I might cancel my June trip to Boston.” | The digest was empty. It also omitted the morning task. |
| “I've canceled my June trip to Boston. I don't need to look for flights anymore.” | The digest showed the cancellation and omitted the flight search. |
| “My friend canceled her June trip to Boston. I'm still going.” | The note included both statements. It still contained my friend's plans. |

I then moved the explicit cancellation to the next day. On the first night I kept “I need to look for flights.” The note had already lost the destination and month. The next digest was empty, and the old task remained until I used Undo. A future review screen needs to show the old task next to the new quote so I can confirm which plan changed.

The [replay](testing/replay_travel.py) uses typed examples and temporary storage. It tests the night processor and saved notes independently of the microphone, participants and Muse.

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

The [test protocol](testing/protocol.md) asks whether someone can identify the microphone state, stop listening without instructions, mark a passage and recognize an inaccurate suggestion on the review page. It separates consent to participate from permission to record or share footage.

In a bench test on the Pi, a software mute command closed the capture stream. Restoring listening reopened it, and the web page followed both changes. A separate test used synthesized speech to check recognition on the Pi and the keep-and-withdraw sequence across devices. These tests establish device behavior. They do not measure whether a new user can understand the controls.

The participant study and video are pending. The next test asks someone to check which flight task is still saved, find the source and withdraw the outdated note. I will compare their expectations with the saved notes and repeat the task after revising the design.

## 6. Reflections on process

My individual reflection is a separate course submission.

## 7. Group work distribution questionnaire

Solo project by Hanle Gu. I was responsible for the device design, hardware integration, software, testing and documentation. There were no student teammates. The separate course questionnaire is not included here.

## AI use

I supplied the hardware photographs, confirmed the enclosure height and chose to work on the case before the laptop mount. Claude Code produced the starting model for a bare board. OpenAI Codex adapted the OpenSCAD geometry to my hardware, helped develop the slide locks, generated the CAD views and checked the printable parts.

Claude Code also helped turn the project plan into a build schedule, worked on the original capture and review software and benchmarks, and drafted the initial documentation. Codex helped with the Pi display and capture controls, model adapters, evidence checking, dashboard, memory connector, evaluation, the fictional travel replay and editing this write-up. I also used language models inside the prototype to generate and check note candidates.

The concept came from my own class work. The early sketches and personal reflection have been left for me to supply independently. The example dashboard uses fictional data. Software tests and generated examples are identified separately from participant evidence.
