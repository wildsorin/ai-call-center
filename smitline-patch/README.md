# Smitline patch

`smitline-0.3.20-aicall.diff` holds our local changes to Smitline release 0.3.20 (commit `6e9124e`),
produced with `git diff`. It touches five files under `meeting-runtime/`: `briefing.py`, `call_brief.py`,
`phone_keys.py`, `phone_line.py`, `phone_prompts.py`.

## Apply

```sh
cd /opt/smitline
git checkout 6e9124e            # release 0.3.20
git apply --check /path/to/smitline-0.3.20-aicall.diff
git apply /path/to/smitline-0.3.20-aicall.diff
```

Then restart the daemon with `engine/restart-safe.sh` (it waits until no call is in progress).

## What it changes

- Larger limits for the call context, so a full script reaches the voice (`VOICE_NOTES_TOKENS`, `MAX_CONTEXT`).
- Four tools for the assistant: `cauta_proprietati`, `info_king_imobiliare`, `trimite_oferte_whatsapp` (outbound
  calls only), `noteaza`. They are added only when `/opt/smitline/.aicall-props.key` exists. `suna_inapoi` is
  defined here but used only by `engine/aicall-gpt.py` and `engine/el-tools-sync.py`.
- Faster opening: the voice session is opened while the phone rings, and the greeting does not wait for the
  end of the person's "hello".
- Call behaviour: hang up after 25 s without a word, hang up when the person says "închide", softer
  interruption handling, a short "are you there?" after 3.5 s of silence, optional filler and typing sounds.
- Audio pacing on the local clock instead of the provider clock, and a larger output cushion.

## Things to know before you apply it

- The patch was sanitized by hand for publication (hosts, names and a phone number replaced by environment
  variables, an unrelated `package-lock.json` hunk dropped). Hunk line counts were checked, and the edited
  blocks were compiled, but the result was **not** re-applied to a fresh Smitline checkout. Run
  `git apply --check` first.
- It imports an optional module `king_ambient` (background typing, fillers, back-channel sounds) that is
  **not** in this repository. The import is inside `try/except`; without the module those sounds are off and
  the rest works.
- It keeps Smitline's spoken notice that the call is recorded and the AI disclosure on every call.
- New code reads `AICALL_SITE_BASE`, `AICALL_BRAND`, `AICALL_ASSISTANT_NAME` and several `KING_*` switches
  from the process environment of the Smitline daemon (see `.env.example`).
- Prompts and tool descriptions are in Romanian and English and name the brand "King Imobiliare".
