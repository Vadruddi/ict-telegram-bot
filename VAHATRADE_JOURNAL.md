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
| YONOTE_ROOT_ID | UUID of the root page titled OpenWawes |
| YONOTE_PARENT_ID | UUID of the fallback section under that root (Карточки сделок) |
| YONOTE_TF_PARENTS | JSON map of signal timeframe to section under OpenWawes, e.g. {"D1":"...","H4":"...","H1":"...","288m":"...","M15":"...","M5":"..."}; each signal card and its screenshots are created in the section of the timeframe that produced the signal (Статистика D1, Статистика H1, ...). A missing known section is created under the root automatically. |
| YONOTE_STATE_ID | UUID of the service page under OpenWawes ("Служебное состояние бота") that stores a snapshot of `active_trades`. On startup the bot restores open trades from it, so TP/SL events keep working after a Render restart/deploy even though the local SQLite DB is ephemeral. The snapshot is only written after a successful restore, so an empty local DB never overwrites it. |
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

## Signal card charts

A signal card gets the original Telegram chart of the signal timeframe plus
journal charts only for that timeframe and lower ones (higher TFs are never
attached). Order: D1 → 288m → H4 → H1 → M15 → M5. Examples: an M5 signal has
only the M5 chart; an H1 signal has H1, M15 and M5; a D1 signal has only the
D1 original chart plus H4 (no 288m/H1/M15/M5). The signal timeframe itself is
not duplicated when the original bot PNG is already attached.

## Open / closed trade boards

Under OpenWawes the bot maintains plain-text boards (no screenshots) in the
existing sections, found/created by title under the root:

- «Активные сделки» — open trades with timeframe, direction, entry, current
  stop (marked БУ after TP1 / «на TP1» after TP2), TP1–TP3, status, last price
  and current P/L in R, plus a link to the card;
- «Закрытые сделки» — trades closed by stop, breakeven/trailing, final TP,
  reversal or manual close, with result in R and link to the card;
- «Общая статистика», «Статистика по монетам» — summary tables (win rate, sum R,
  breakdown by timeframe / result / coin);
- «Карточки сделок» — index of links to all cards (cards themselves stay in
  «Статистика <TF>»).

The journal background worker re-renders the boards every 10 seconds from the
local `active_trades` / `closed_trades` tables and writes only changed sections.
The managed content is wrapped in `<!-- VAHATRADE_BOARD_START -->` …
`<!-- VAHATRADE_BOARD_END -->` markers; manual text outside the block is kept.
Closed trades are included in the YouNote state snapshot and restored after a
restart, so the history survives ephemeral Render storage too.

## Trade events (TP / SL / breakeven)

The signal card lives in the section of its entry timeframe. When an active
trade reaches TP1, TP2, the final TP, or a stop (including breakeven after TP1),
a new chart is rendered as in the bot and appended to that same card with a
unique event marker (`Journal event <RESULT> <signal_id>`). TP1 explicitly
marks that the stop is moved to breakeven (БУ). Pending events are stored in
the local SQLite `journal_events` table and retried by a background worker; an
existing marker prevents duplicate screenshots.

Run `python -m unittest discover -s . -p "test_*.py"` for offline tests
(including `test_journal`, `test_journal_recovery`, `test_journal_events`).
The native Yonote attachment embedding and signed storage origins must be
confirmed using the actual account. Free Render can sleep or restart; the
in-memory background queue is bounded and not durable while `journal_events`
lives in the ephemeral SQLite database. A failure is logged without
credentials; a partial document is not automatically resent to avoid
duplicates. Review and repair it manually. No actual trade fill or result is
inferred.
