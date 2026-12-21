# AI call center glue for Smitline

Scripts that a Romanian real-estate agency (King Imobiliare) runs on one VPS to make and receive phone calls
with an AI voice assistant. They sit on top of [Smitline](https://github.com/kaelorlabs/smitline)
(Apache-2.0), which does the telephony and the realtime voice. This repository adds:

- a second voice engine (an ElevenLabs agent) next to Smitline's OpenAI realtime voice;
- live tools the assistant can call during a conversation (search the agency's listings, look up public
  information, send offers on WhatsApp, schedule a call back, take notes);
- inbound and outbound calls through an office mobile phone, for the OpenAI voice;
- a listen-only relay for hearing a call live;
- post-call transcription, timing metrics and channel analysis;
- a sync loop that takes call requests from a website and sends finished calls back to it.

It is the code as it runs, published for reference. It is not a packaged product: paths are fixed, prompts
are written for one agency, and several parts it talks to are not included (see "What is not included").

## Architecture

```text
  website (yours)                              VPS, everything under /opt/smitline
 ┌──────────────────────┐   jobs / results   ┌──────────────────────────────────────────────────┐
 │ /aicall/api.php      │◄──────────────────►│ aicall-sync.py   polls jobs every 2 s, starts    │
 │  (not included)      │   call.json,       │                  calls, uploads calls, audio,    │
 │                      │   events, audio    │                  transcripts and metrics         │
 │ /aicall/props.php    │◄───── tools ───────┤                                                  │
 │ /aicall/kb.php       │   (search, info,   │  three ways a call is carried:                   │
 │  (examples/site-php) │   WhatsApp, call   │                                                  │
 └──────────────────────┘   back, digest)    │  1. Smitline daemon (patched)                    │
                                             │     Twilio ◄─► OpenAI realtime voice             │
        Twilio ◄──── /el/twiml, /el/status ──┤  2. el_calls.py + aicall-el.py  (port 8768)      │
        (phone network)   /el/amd, /el/rec   │     Twilio ◄─► ElevenLabs agent                  │
                                             │  3. aicall-gpt.py               (port 8769)      │
        office phone ◄─ Bluetooth ─► PC ─────┤     phone bridge ◄─► OpenAI realtime voice       │
        bridge (not included)  /el/inbound/* │                                                  │
                               wss /gpt/ws   │  aicall-listen.py               (port 8767)      │
        browser ◄──────── /listen/<call> ────┤     listen-only audio relay, /listen/health      │
                                             └──────────────────────────────────────────────────┘
```

All three services listen on `127.0.0.1`; a reverse proxy with TLS publishes `/el/`, `/gpt/` and `/listen/`.
The Smitline daemon is expected on `127.0.0.1:8765` (API) and `:8766` (health).

Every call, whatever carried it, ends up as a folder `call-<hex>/` holding `call.json`, `events.jsonl` and a
recording, in the same shape Smitline uses, so one sync loop handles all of them.

## What each file does

### `engine/`

| File | Role |
| --- | --- |
| `el_calls.py` | Library. ElevenLabs calls through Twilio (dial, TwiML, status, answering-machine detection, polling the transcript, summary, cost, recording), the inbound routing decision, the queue for calls through the office phone, prompt building (rules, conversation history, listings digest), the demo-line limits. |
| `aicall-el.py` | HTTP server on port 8768: Twilio webhooks (`/el/twiml`, `/el/status`, `/el/amd`, `/el/rec`), the phone-bridge endpoints (`/el/inbound/*`), audio clips (`/el/clip/*`). |
| `aicall-gpt.py` | WebSocket server on port 8769 (`/gpt/ws`): carries a phone-bridge call on the OpenAI realtime voice. Handles barge-in, filler and typing sounds, tool calls, hang-up on request, transcript events. |
| `aicall-sync.py` | Main loop. Fetches jobs from the website and starts each call on the right path, polls ElevenLabs calls, uploads `call.json`, events, audio, the post-call transcript and quality metrics. |
| `aicall-listen.py` | Port 8767. Relays the live audio of a call to a browser, given a signed link valid until its `exp` time; `/listen/health` reports whether Smitline, Twilio, ElevenLabs and OpenAI answer. |
| `aicall_stt.py` | After a call: transcribes the stereo recording with ElevenLabs Scribe, one channel per speaker. |
| `aicall_metrics.py` | Per-call metrics: reply latency (p50, p95, max), time to first word, speech gaps, overlap, barge-ins, and a technical score. |
| `aicall-analiza.py` | Command-line report over stereo recordings: who speaks first, reply gaps, overlap, talk time. |
| `el-setup.py` | One-off: creates the ElevenLabs agent and stores its ID in `.el-agent`. |
| `el-tool-props.py` | One-off: registers the listing-search webhook tool on the ElevenLabs agent. |
| `el-tools-sync.py` | Copies the tool definitions from the patched `phone_prompts.py` to the ElevenLabs agent, so both engines have the same tools. |
| `el-samples.py`, `voice-samples.py` | Generate one short sample per voice (ElevenLabs, OpenAI). |
| `restart-safe.sh` | Restarts the Smitline daemon only when no call is in progress (waits up to 20 minutes). |

### `smitline-patch/`

Our changes to Smitline 0.3.20 as one diff, and a note on applying it. See `smitline-patch/README.md`.

### `systemd/`

Units for the four services: `aicall-sync`, `aicall-el`, `aicall-gpt`, `aicall-listen`. The unit of the
Smitline daemon itself (`smitline.service`) comes from your Smitline installation.

### `examples/site-php/`

`props.php` and `kb.php`: the website endpoints the tools call. They depend on the agency site's private
libraries and are shipped as reference only: they show the request fields, the server-side whitelist of
listing fields (owner data and the apartment number never reach the model) and the JSON returned.

## What is not included

- **The website API** (`/aicall/api.php`) and its dashboard. The engine uses these operations, all
  authenticated with the shared key in `.aicall.key`: `op=jobs` (calls to make, hang-up requests),
  `op=jobdone&job=…` (result of starting a call), `op=ingest&id=…&kind=call|events|audio|stt|quality`
  (upload), `op=inbound_ctx&caller=…` (what the site knows about a caller).
- **The phone bridge**: a program on a PC that holds an office mobile phone over Bluetooth, answers and
  dials on it, and exchanges audio with this server. It speaks the ElevenLabs agent socket protocol
  (`user_audio_chunk` in, `audio` / `interruption` / transcripts out), which `aicall-gpt.py` also implements.
- **`king_ambient`**, the module the patch uses for background typing and filler sounds, and the audio
  clips under `king-clips/` (fillers, typing, a jingle). Without them those sounds are skipped.
- **The reverse-proxy configuration** and the Smitline unit file.

## Requirements

- A Linux server with systemd. The code uses `fcntl`, fixed paths under `/opt/smitline`, and `systemctl`.
- Smitline 0.3.20 installed at `/opt/smitline`, with its Python virtualenv at `/opt/smitline/.venv` and
  Node.js (the sync loop prepends `/opt/node22/bin` to `PATH`).
- Python 3, at most 3.12 (the files were compile-checked with 3.12 only). `aicall-gpt.py` imports `audioop`,
  which Python 3.13 removed; it also needs `aiohttp`.
- `ffmpeg`, `ffprobe` and `curl` on the server.
- Accounts: Twilio (with your caller-ID numbers), OpenAI (realtime voice), ElevenLabs (agents, Scribe).
- A website that implements the API above and the two tool endpoints.
- A reverse proxy with a TLS certificate for the public URL.

## Setup

1. Install Smitline 0.3.20 at `/opt/smitline` and check that a plain Smitline call works.
2. Apply the patch (`smitline-patch/README.md`).
3. Copy `engine/*` into `/opt/smitline/`.
4. Create `/opt/smitline/.env` from `.env.example` (mode 600). Mind the format rules at the top of that file.
5. Create the key files, each a single line, mode 600:

   | File (under `/opt/smitline`) | Content |
   | --- | --- |
   | `.aicall.key` | key shared with the website API (upload, jobs, signed listen links) |
   | `.aicall-props.key` | key the tool endpoints expect in `X-Aicall-Key`; its presence also switches the tools on in the patch |
   | `.el-inbound-key` | key the phone bridge sends in `X-Inbound-Key` |

   The scripts write `.el-agent`, `.el-tool-props`, `.el-tools.json` and `.aicall-sync.json` themselves.
6. Create the ElevenLabs agent and its tools: `python3 el-setup.py`, then `python3 el-tool-props.py`, then
   `python3 el-tools-sync.py` (run the last one again whenever the tool definitions change).
7. Point the reverse proxy at the three local ports: `/el/` → 8768, `/gpt/` → 8769 (WebSocket), `/listen/` →
   8767 (no response buffering).
8. Install the units from `systemd/` and enable them.
9. Optional: `python3 el-samples.py` and `.venv/bin/python voice-samples.py` for voice samples.

Restart Smitline with `restart-safe.sh`, not with a plain `systemctl restart`, or a call in progress is cut.

## How an outbound call flows

1. The website queues a job: number, objective, optional full script, voice, language, caller ID.
2. `aicall-sync.py` reads it (`op=jobs`) and picks the path from the job:
   - **voice `el-…`** → `el_calls.dial()`: asks Twilio to call, with `/el/twiml` as the instructions URL.
     When the person answers, Twilio fetches `/el/twiml`; the server registers the call with ElevenLabs
     (prompt, voice, first sentence for this call) and returns the TwiML ElevenLabs gives back.
   - **`from` = `bt`** → `el_calls.bt_queue()`: the job waits for the phone bridge, which dials on the office
     phone and connects the audio to ElevenLabs or to `/gpt/ws`. A job not taken in 10 minutes is dropped.
   - **anything else** → the Smitline command line (`smitline call --to … --objective … --context …`), on
     the OpenAI realtime voice through Twilio.
3. The prompt is the objective or script, plus the last conversations with that number (30 days), plus a
   digest of the active listings fetched from the site and cached for 5 minutes.
4. During the call the transcript is written to `events.jsonl` and uploaded as it grows.
5. After the call: summary, outcome, cost, recording, then the channel-separated transcript and the
   metrics. All of it is uploaded with `op=ingest`.

Calls are capped at 5 minutes. A call where the other side says nothing for 25 seconds is ended. On
ElevenLabs calls, a voicemail greeting recognised in the transcript also ends the call.

## How an inbound call flows

Inbound calls arrive on the office phone, not on Twilio.

1. The phone bridge sees the incoming call and posts the caller's number to `/el/inbound/start`.
2. `el_calls.inbound_start()` opens the call folder and decides who answers:
   - the owner's number → the OpenAI voice, greeted by name;
   - someone we called in the last 30 days → the same engine and voice as that call, with its script,
     summary and transcript in the prompt, so the conversation continues;
   - a caller the website recognises from a campaign → that campaign's persona;
   - the demo line → the assistant with a short time limit and per-caller limits;
   - anyone else → the OpenAI voice by default, or the ElevenLabs agent.
3. The bridge answers and connects the audio to the chosen engine, then reports the conversation ID, the
   end of the call and the recording (`/el/inbound/conv`, `/end`, `/rec`).
4. From there the call is polled, summarised and uploaded like any other.

## Tools the assistant can call

| Tool | What it does |
| --- | --- |
| `cauta_proprietati` | Searches the agency's listings by code, transaction, type, rooms, price range, area, sector, minutes to the metro, parking, size, year, furnishing, bathrooms, floor, heating, pets, or free text. The site returns only whitelisted fields. |
| `info_king_imobiliare` | Looks up public information about the agency: services, commission, how renting and selling work, guides and articles. |
| `trimite_oferte_whatsapp` | Sends up to three listings, a public link, a listing's video link or its photos to the person on the call by WhatsApp. |
| `suna_inapoi` | Schedules a call back after a delay the person asked for (10 seconds to 24 hours). Not available on the Smitline path. |
| `noteaza` | Writes a short note of something the person said, shown later with the call. Not registered on the ElevenLabs agent. |
| `end_call` | Smitline's own tool for hanging up. |

The tool names and their parameters are Romanian. The OpenAI paths call the site directly from the server;
the ElevenLabs agent calls the same URLs as webhook tools.

## Running cost

The owner has publicly stated a cost of roughly 0.05 to 0.13 USD per minute all-in. That is the owner's own
measurement on this setup, not a benchmark; your figure depends on the engine, the voice model, the length of
the prompt and your phone rates. Calls through the office phone use the phone plan's minutes and carry no
Twilio charge.

For ElevenLabs calls the code stores a cost per call: Twilio minutes at a fixed rate per started minute
(constants in `el_calls.py`, set for calls to Romanian numbers) plus the amount ElevenLabs reports, or its
credits converted at a fixed rate when no amount is reported.

## Known limits

- **One call at a time per line.** A phone line carries a single call; the office-phone path handles
  exactly one call, and jobs for it wait in a queue.
- **Romanian prompts.** Prompts, tool names, most comments and log messages are in Romanian. There is an
  English mode for a call, but the listings data stays Romanian.
- **Written for one agency.** The brand and the assistant's name are configurable in greetings
  (`AICALL_BRAND`, `AICALL_ASSISTANT_NAME`); the long prompts still name "King Imobiliare" and its sites,
  and one campaign persona is hardcoded. Treat the prompts as examples to rewrite.
- **Site endpoints are examples.** `examples/site-php/` cannot run without the site's own libraries, and
  the sync API is described here, not shipped.
- **Fixed paths.** `/opt/smitline` is hardcoded across the scripts.
- **Romanian phone rules.** Number matching uses the last 9 digits, call-back numbers are rebuilt with the
  `+40` prefix, and the Twilio rates are those for Romania.
- **Services run as root** in the unit files as shipped.
- **Recording and disclosure.** This copy keeps Smitline's spoken recording notice and every persona says it
  is an AI assistant. Check the law where you call before changing either.
- **No tests.** The files compile; nothing here has an automated test suite.

## License

Apache-2.0, see `LICENSE` and `NOTICE`. Smitline is a separate project under its own Apache-2.0 license.

## Pe scurt (RO)

Codul de legătură cu care o agenție imobiliară din România dă și primește apeluri telefonice cu un asistent
vocal AI, pe un singur VPS, peste proiectul open-source Smitline. Telefonia e Twilio (sau un telefon de
birou legat prin Bluetooth la un calculator), vocea e OpenAI realtime sau un agent ElevenLabs. În timpul
apelului asistentul caută în anunțurile agenției, răspunde din informațiile publice, trimite oferte pe
WhatsApp, programează un apel înapoi și ia notițe. După apel rămân transcrierea, rezumatul, costul,
înregistrarea și câteva măsurători de calitate, trimise către site.

Nu e un produs gata de instalat: căile sunt fixe (`/opt/smitline`), prompturile sunt în română și scrise
pentru o singură agenție, iar API-ul site-ului, puntea de pe calculator și clipurile audio nu sunt incluse.
Cele două fișiere PHP sunt doar exemple. Costul de 0,05–0,13 USD pe minut este măsurătoarea proprietarului,
nu o garanție. Licență: Apache-2.0.
