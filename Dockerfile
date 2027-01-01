FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-dejavu-core \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY config.py data_feed.py wave_chart.py neowave_engine.py wave_params.py ict_engine.py bingx_trader.py chart_renderer.py profit_protection.py telegram_bot.py main.py journal_charts.py yonote_journal.py journal_stops.py trade_state_store.py journal_boards.py skill_gate.py ./

ENV PYTHONUNBUFFERED=1
ENV PORT=7860

EXPOSE 7860

CMD ["python", "main.py", "--headless"]
