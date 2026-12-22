# VahaTrade journal integration (opt-in)

The scanner, engine, Telegram rendering, existing orders and alerts are unchanged.
Only the two existing new-signal registration paths enqueue a separate background
task. No signal is inferred from message text. No digest/forecast/price alert is
exported. No trading keys are needed. No extra server or paid Render instance.

## Configuration on the existing Render service

Do not publish secrets in GitHub. Keep the token and the following values in
Render Environment (not in source control). A dedicated Yonote API credential
with write access only to the new journal collection is recommended; the writer
additionally verifies the destination before any create.

| Variable | Value |
|---|---|
| VAHATRADE_JOURNAL_ENABLED | 1 (unset or 0 disables) |
| YONOTE_BASE_URL | HTTPS origin of your Yonote workspace, no trailing path |
| YONOTE_API_TOKEN | dedicated secret Yonote token |
| YONOTE_ROOT_ID | UUID of the root page titled VahaTrade Signals |
| YONOTE_PARENT_ID | UUID of the ICT child of that root |
| YONOTE_UPLOAD_HOSTS | exact approved signed upload/download storage hostname(s), comma-separated (no URL or wildcard); use hosts verified by the existing local VahaTrade uploader |

A disabled or incompletely configured integration does not make network calls
to Yonote. The opt-in is independent of the existing local MCP tunnel.

## Charts

The first attachment is the exact original PNG the bot rendered for the Telegram signal (copied immediately, never regenerated). Then follow the six source charts. Seven images total when all inputs exist.

Up to 150 source candles per frame D1, 288m, H1, M15, M5, M3. Original report
labels, wave endpoints, FVG, sweeps and SMT text are included wherever the
existing engine supplies them. The ICT engine returns reports but not wave
charts, so only its coordinate mapping is reconstructed from the same original
input and the same public build_wave_chart parameters. No new wave pattern
detection is run. Lower timeframes without native labels are not annotated with
guessed patterns. M3 is aggregated from complete sets of M1 bars.

The six source charts have source-basis entry/SL/TP levels, red risk and green
target zones, R for each target, and a UTC+3 signal marker. Source candles can
contain the last partial candle captured by the bot; this is the bot's original
snapshot, not a reconstruction after the fact. Existing bot aggregation is
preserved, including its 288m source aggregation.

Only one chart set is generated. The futures stop from the bot appears as
separate text in the source chart and the card. Entry and TP values are
original source/spot references, not guaranteed futures levels or fills.
No additional futures images are generated.

## Delivery and safety

The card title follows the existing VahaTrade MCP convention, including UTC
minute. Duplicate title under the target bot page is skipped. Upload requires
an exact allowlisted HTTPS storage host; storage receives only the PNG and its
signed form, not the Yonote credential. The bytes are checked via the
authenticated attachment redirect before embedding the image. No old
documents, shares or deletes are touched.

Run `python -m unittest -v test_journal` for offline tests. This branch is
not deployed or live-verified against the account. Do a controlled first live
test with the existing journal before merging/deployment. The native Yonote
attachment embedding and signed storage origins must be confirmed using the
actual account. Free Render can sleep or restart; the in-memory background
queue is bounded and not durable. A failure is logged without credentials;
a partial document is not automatically resent to avoid duplicates. Review
and repair it manually. No actual trade fill or result is inferred.
