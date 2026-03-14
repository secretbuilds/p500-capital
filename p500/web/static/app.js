/* ============================================================
   P500 CAPITAL — Trading Dashboard Application
   ============================================================ */

(function () {
  'use strict';

  // -----------------------------------------------------------
  // Helpers
  // -----------------------------------------------------------

  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => [...(root || document).querySelectorAll(sel)];

  function formatUSD(value) {
    if (value == null || isNaN(value)) return '\u2014';
    const abs = Math.abs(value);
    const prefix = value < 0 ? '-' : '';
    return prefix + '$' + abs.toLocaleString('en-US', {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function formatPct(value) {
    if (value == null || isNaN(value)) return '\u2014';
    return (value >= 0 ? '+' : '') + value.toFixed(1) + '%';
  }

  function formatProb(value) {
    if (value == null || isNaN(value)) return '\u2014';
    return value.toFixed(2);
  }

  /** Format probability as percentage string (e.g. 0.72 -> "72%") */
  function formatProbPct(value) {
    if (value == null || isNaN(value)) return '\u2014';
    return (value * 100).toFixed(1) + '%';
  }

  function formatTime(isoStr) {
    if (!isoStr) return '\u2014';
    try {
      const d = new Date(isoStr);
      return d.toLocaleTimeString('en-US', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });
    } catch {
      return '\u2014';
    }
  }

  function formatDuration(totalSeconds) {
    if (totalSeconds == null || isNaN(totalSeconds)) return '0:00:00';
    const h = Math.floor(totalSeconds / 3600);
    const m = Math.floor((totalSeconds % 3600) / 60);
    const s = Math.floor(totalSeconds % 60);
    return h + ':' + String(m).padStart(2, '0') + ':' + String(s).padStart(2, '0');
  }

  function pnlClass(value) {
    if (value > 0) return 'text-profit';
    if (value < 0) return 'text-loss';
    return '';
  }

  function flashElement(el, isProfit) {
    el.classList.remove('value-flash-profit', 'value-flash-loss');
    void el.offsetWidth; // force reflow to restart animation
    el.classList.add(isProfit ? 'value-flash-profit' : 'value-flash-loss');
  }

  /** Create a DOM element with optional classes and text content */
  function createElement(tag, classNames, textContent) {
    const el = document.createElement(tag);
    if (classNames) {
      (Array.isArray(classNames) ? classNames : [classNames]).forEach(function (c) {
        if (c) el.classList.add(c);
      });
    }
    if (textContent != null) el.textContent = textContent;
    return el;
  }

  /** Remove all children from an element */
  function clearChildren(el) {
    while (el.firstChild) {
      el.removeChild(el.firstChild);
    }
  }

  // -----------------------------------------------------------
  // State
  // -----------------------------------------------------------

  const state = {
    portfolio: null,
    risk: null,
    traders: [],
    trades: [],
    decisions: [],
    health: null,
    marketTickers: [],
    marketData: {},
    equityHistory: [],
    previousValues: {},
  };

  // -----------------------------------------------------------
  // API Fetching
  // -----------------------------------------------------------

  async function apiFetch(path) {
    try {
      const res = await fetch(path);
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return await res.json();
    } catch (err) {
      console.warn('[API] ' + path + ' failed:', err.message);
      return null;
    }
  }

  async function fetchAll() {
    const [portfolio, risk, traders, trades, decisions, health, history] = await Promise.all([
      apiFetch('/api/portfolio'),
      apiFetch('/api/risk'),
      apiFetch('/api/traders'),
      apiFetch('/api/trades?limit=50'),
      apiFetch('/api/director/decisions?limit=20'),
      apiFetch('/api/health'),
      apiFetch('/api/portfolio/history?limit=200'),
    ]);

    if (portfolio) {
      state.portfolio = portfolio;
      renderPortfolio();
    }
    if (risk) {
      state.risk = risk;
      renderRisk();
    }
    if (traders) {
      state.traders = traders;
      renderTraders();
      fetchMarketData(traders);
    }
    if (trades) {
      state.trades = Array.isArray(trades) ? trades : [];
      renderTrades();
    }
    if (decisions) {
      state.decisions = Array.isArray(decisions) ? decisions : [];
      renderDirector();
    }
    if (health) {
      state.health = health;
      renderHealth();
    }
    if (history) {
      state.equityHistory = Array.isArray(history) ? history : [];
      renderChart();
    }
  }

  async function fetchMarketData(traders) {
    const tickers = new Set();
    (traders || []).forEach(function (t) {
      if (t.ticker) tickers.add(t.ticker);
    });
    state.marketTickers = [...tickers];

    const results = await Promise.all(
      state.marketTickers.map(function (ticker) {
        return apiFetch('/api/market/' + encodeURIComponent(ticker));
      })
    );

    results.forEach(function (data, i) {
      if (data) {
        state.marketData[state.marketTickers[i]] = data;
      }
    });

    renderMarket();
  }

  // -----------------------------------------------------------
  // Renderers
  // -----------------------------------------------------------

  function renderPortfolio() {
    const p = state.portfolio;
    if (!p) return;

    updateMetric('metricEquity', formatUSD(p.total_equity), p.total_equity, 'total_equity');
    updateMetric('metricPnl', formatUSD(p.realized_pnl), p.realized_pnl, 'realized_pnl');
    updateMetric('metricDeployment', formatPct(p.deployment_pct), p.deployment_pct, 'deployment_pct');

    const peak = $('#metricPeak');
    if (peak) peak.textContent = formatUSD(p.peak_equity);

    const drawdown = $('#metricDrawdown');
    if (drawdown) {
      drawdown.textContent = formatPct(p.drawdown_pct ? -Math.abs(p.drawdown_pct) : 0);
      drawdown.className = 'mono ' + (p.drawdown_pct > 0 ? 'text-loss' : '');
    }

    const reserve = $('#metricReserve');
    if (reserve) reserve.textContent = formatUSD(p.reserve);

    // Color the PnL value
    const pnlEl = $('#metricPnl');
    if (pnlEl) {
      pnlEl.classList.remove('text-profit', 'text-loss');
      if (p.realized_pnl > 0) pnlEl.classList.add('text-profit');
      else if (p.realized_pnl < 0) pnlEl.classList.add('text-loss');
    }
  }

  function updateMetric(id, displayValue, rawValue, key) {
    const el = $('#' + id);
    if (!el) return;
    const prev = state.previousValues[key];
    el.textContent = displayValue;
    if (prev !== undefined && prev !== rawValue) {
      flashElement(el, rawValue > prev);
    }
    state.previousValues[key] = rawValue;
  }

  function renderRisk() {
    const r = state.risk;
    if (!r) return;

    // Heat zone
    const heatEl = $('#metricHeat');
    if (heatEl) {
      const zone = (r.heat_zone || 'unknown').toUpperCase();
      heatEl.textContent = zone;
      heatEl.className = 'metric-value heat-' + (r.heat_zone || 'low').toLowerCase();
    }

    const heatMul = $('#metricHeatMul');
    if (heatMul) heatMul.textContent = r.heat_multiplier != null ? r.heat_multiplier.toFixed(2) + 'x' : '\u2014';

    // Risk gauge
    const heatPct = heatZoneToPct(r.heat_zone);
    const gaugeFill = $('#gaugeFill');
    const gaugeLabel = $('#gaugeLabel');
    if (gaugeFill) gaugeFill.style.width = heatPct + '%';
    if (gaugeLabel) gaugeLabel.textContent = (r.heat_zone || '\u2014').toUpperCase();

    // Details
    const drawdown = $('#riskDrawdown');
    if (drawdown) {
      drawdown.textContent = formatPct(r.drawdown_pct ? -Math.abs(r.drawdown_pct) : 0);
      drawdown.className = 'mono ' + (r.drawdown_pct > 2 ? 'text-loss' : r.drawdown_pct > 0 ? 'text-warning' : '');
    }

    const maxTrade = $('#riskMaxTrade');
    if (maxTrade) maxTrade.textContent = formatPct(r.max_per_trade_pct);

    // Circuit breaker
    const cb = r.circuit_breaker || {};
    const dailyLoss = $('#riskDailyLoss');
    if (dailyLoss) dailyLoss.textContent = formatPct(cb.daily_loss_pct ? -Math.abs(cb.daily_loss_pct) : 0);

    const breakers = $('#riskBreakers');
    if (breakers) breakers.textContent = String((cb.breakers_fired || []).length);

    const cbBadge = $('#circuitBreakerBadge');
    if (cbBadge) {
      if (cb.is_halted) {
        cbBadge.textContent = 'HALTED';
        cbBadge.className = 'badge badge-small badge-halted';
      } else if ((cb.breakers_fired || []).length > 0) {
        cbBadge.textContent = 'TRIGGERED';
        cbBadge.className = 'badge badge-small badge-warning';
      } else {
        cbBadge.textContent = 'NORMAL';
        cbBadge.className = 'badge badge-small badge-info';
      }
    }

    const haltRow = $('#haltRow');
    const haltUntil = $('#riskHaltUntil');
    if (cb.is_halted && cb.halt_until) {
      if (haltRow) haltRow.style.display = 'flex';
      if (haltUntil) haltUntil.textContent = formatTime(cb.halt_until);
    } else {
      if (haltRow) haltRow.style.display = 'none';
    }
  }

  function heatZoneToPct(zone) {
    const map = { low: 20, medium: 45, high: 70, critical: 95 };
    return map[(zone || 'low').toLowerCase()] || 10;
  }

  function renderTraders() {
    const tbody = $('#tradersBody');
    if (!tbody) return;

    const traders = state.traders;
    const count = $('#traderCount');
    if (count) count.textContent = String(traders.length);

    clearChildren(tbody);

    if (!traders.length) {
      const tr = createElement('tr', 'empty-row');
      const td = createElement('td', null, 'No active traders');
      td.setAttribute('colspan', '6');
      td.style.textTransform = 'uppercase';
      td.style.letterSpacing = '0.8px';
      td.style.fontSize = '11px';
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    traders.forEach(function (t) {
      const cfg = t.config || {};
      const tr = document.createElement('tr');

      const tdId = createElement('td', null, t.trader_id || '\u2014');
      const tdTicker = document.createElement('td');
      const tickerStrong = createElement('strong', null, t.ticker || '\u2014');
      tdTicker.appendChild(tickerStrong);
      const tdContract = createElement('td', null, t.contract_type || '\u2014');
      const tdStrategy = createElement('td', null, cfg.strategy_name || '\u2014');

      const tdStatus = document.createElement('td');
      const statusPill = createElement('span',
        ['status-pill', 'status-' + (t.status || 'idle').toLowerCase()],
        t.status || 'unknown'
      );
      tdStatus.appendChild(statusPill);

      const tdKelly = createElement('td', 'col-numeric',
        cfg.kelly_base != null ? cfg.kelly_base.toFixed(2) : '\u2014'
      );

      tr.appendChild(tdId);
      tr.appendChild(tdTicker);
      tr.appendChild(tdContract);
      tr.appendChild(tdStrategy);
      tr.appendChild(tdStatus);
      tr.appendChild(tdKelly);
      tbody.appendChild(tr);
    });
  }

  /** Build a single trade <tr> element */
  function buildTradeRow(t) {
    const tr = document.createElement('tr');
    tr.dataset.tradeKey = tradeKey(t);

    const tdTime = createElement('td', null, formatTime(t.timestamp));
    const tdTrader = createElement('td', null, t.trader_id || '\u2014');

    const tdSide = document.createElement('td');
    const sideSpan = createElement('span',
      (t.side || '').toLowerCase() === 'buy' ? 'side-buy' : 'side-sell',
      (t.side || '\u2014').toUpperCase()
    );
    tdSide.appendChild(sideSpan);

    const tdQty = createElement('td', 'col-numeric', t.quantity != null ? String(t.quantity) : '\u2014');
    const tdPrice = createElement('td', 'col-numeric', formatUSD(t.price));
    const tdCost = createElement('td', 'col-numeric', formatUSD(t.cost));

    const tdStatus = document.createElement('td');
    const statusPill = createElement('span',
      ['status-pill', 'status-' + (t.status || 'pending').toLowerCase()],
      t.status || '\u2014'
    );
    tdStatus.appendChild(statusPill);

    tr.appendChild(tdTime);
    tr.appendChild(tdTrader);
    tr.appendChild(tdSide);
    tr.appendChild(tdQty);
    tr.appendChild(tdPrice);
    tr.appendChild(tdCost);
    tr.appendChild(tdStatus);
    return tr;
  }

  /** Generate a unique key for a trade for DOM diffing */
  function tradeKey(t) {
    return (t.trade_id || '') + '|' + (t.timestamp || '') + '|' + (t.trader_id || '');
  }

  /** Track rendered trade keys to avoid full DOM rebuild */
  let renderedTradeKeys = new Set();

  function renderTrades() {
    const tbody = $('#tradesBody');
    if (!tbody) return;

    const trades = state.trades;
    const count = $('#tradeCount');
    if (count) count.textContent = String(trades.length);

    if (!trades.length) {
      clearChildren(tbody);
      renderedTradeKeys = new Set();
      const tr = createElement('tr', 'empty-row');
      const td = createElement('td', null, 'No trades executed');
      td.setAttribute('colspan', '7');
      td.style.textTransform = 'uppercase';
      td.style.letterSpacing = '0.8px';
      td.style.fontSize = '11px';
      tr.appendChild(td);
      tbody.appendChild(tr);
      return;
    }

    // Build new key set
    const newKeys = new Set(trades.map(tradeKey));

    // If the set of trades has changed significantly, do a full rebuild
    const needsFullRebuild = renderedTradeKeys.size === 0 ||
      trades.length !== renderedTradeKeys.size ||
      trades.some(function (t) { return !renderedTradeKeys.has(tradeKey(t)); });

    if (needsFullRebuild) {
      clearChildren(tbody);
      trades.forEach(function (t) {
        tbody.appendChild(buildTradeRow(t));
      });
      renderedTradeKeys = newKeys;
    }
  }

  function renderDirector() {
    const feed = $('#directorFeed');
    if (!feed) return;

    const decisions = state.decisions;

    clearChildren(feed);

    if (!decisions.length) {
      const empty = createElement('div', 'empty-state', 'No decisions yet');
      feed.appendChild(empty);
      return;
    }

    // Update director mode badge
    if (state.health && state.health.director) {
      const modeBadge = $('#directorModeBadge');
      if (modeBadge) {
        const mode = (state.health.director.mode || '\u2014').toUpperCase();
        modeBadge.textContent = mode;
        modeBadge.className = 'badge badge-small ' +
          (mode === 'AGGRESSIVE' ? 'badge-warning' : mode === 'DEFENSIVE' ? 'badge-down' : 'badge-info');
      }
    }

    decisions.slice(0, 15).forEach(function (d) {
      const item = createElement('div', 'director-item');

      const timeDiv = createElement('div', 'director-item-time', formatTime(d.timestamp));
      const typeDiv = createElement('div', 'director-item-type', d.decision_type || 'Decision');
      const textDiv = createElement('div', 'director-item-text', d.reasoning || '');

      item.appendChild(timeDiv);
      item.appendChild(typeDiv);
      item.appendChild(textDiv);

      if (d.action_taken) {
        const actionDiv = createElement('div', 'director-item-action', d.action_taken);
        item.appendChild(actionDiv);
      }

      feed.appendChild(item);
    });
  }

  function renderHealth() {
    const h = state.health;
    if (!h) return;

    // Uptime
    const uptimeEl = $('#uptime');
    if (uptimeEl) uptimeEl.textContent = 'UP ' + formatDuration(h.uptime_seconds);

    // Connection badges
    const ws = h.ws || {};
    setBadgeStatus('badgeSynth', ws.synth);
    setBadgeStatus('badgePolymarket', ws.polymarket);
    setBadgeStatus('badgeMassive', ws.massive);

    // Director badge
    if (h.director) {
      const dirBadge = $('#badgeDirector');
      if (dirBadge) {
        const isAlive = h.director.last_pulse != null;
        dirBadge.className = 'badge ' + (isAlive ? 'badge-up' : 'badge-down');
      }

      const modeBadge = $('#directorModeBadge');
      if (modeBadge) {
        const mode = (h.director.mode || '\u2014').toUpperCase();
        modeBadge.textContent = mode;
      }
    }
  }

  function setBadgeStatus(id, connected) {
    const el = $('#' + id);
    if (!el) return;
    if (connected === true || connected === 'connected') {
      el.className = 'badge badge-up';
    } else if (connected === false || connected === 'disconnected') {
      el.className = 'badge badge-down';
    } else {
      el.className = 'badge badge-neutral';
    }
  }

  function renderMarket() {
    const grid = $('#marketGrid');
    if (!grid) return;

    const tickers = Object.keys(state.marketData);

    clearChildren(grid);

    if (!tickers.length) {
      const empty = createElement('div', 'empty-state', 'No market data available');
      grid.appendChild(empty);
      return;
    }

    tickers.forEach(function (ticker) {
      const d = state.marketData[ticker];
      if (!d) return;

      const card = createElement('div', 'market-card');

      // Header
      const header = createElement('div', 'market-card-header');
      header.appendChild(createElement('span', 'market-ticker', ticker));
      header.appendChild(createElement('span', 'market-update', formatTime(d.last_update)));
      card.appendChild(header);

      // Volatility
      if (d.volatility != null) {
        card.appendChild(buildMarketRow('Volatility', formatPct(d.volatility)));
      }

      // Percentiles
      const percentiles = d.percentiles || {};
      Object.keys(percentiles).forEach(function (key) {
        card.appendChild(buildMarketRow(key, formatProb(percentiles[key])));
      });

      // Up/Down probs
      const upDown = d.up_down || {};
      const lp = d.lp_probs || {};
      const probs = createElement('div', 'market-probs');

      const probUp = createElement('div', ['prob-box', 'prob-up']);
      probUp.appendChild(createElement('span', 'prob-label', 'UP'));
      probUp.appendChild(createElement('span', 'prob-value', formatProbPct(upDown.up != null ? upDown.up : lp.up)));
      probs.appendChild(probUp);

      const probDn = createElement('div', ['prob-box', 'prob-down']);
      probDn.appendChild(createElement('span', 'prob-label', 'DN'));
      probDn.appendChild(createElement('span', 'prob-value', formatProbPct(upDown.down != null ? upDown.down : lp.down)));
      probs.appendChild(probDn);

      card.appendChild(probs);

      // Polymarket prices
      if (d.polymarket_yes_price != null) {
        const yesRow = buildMarketRow('Polymarket YES', formatUSD(d.polymarket_yes_price));
        yesRow.style.marginTop = '8px';
        const yesVal = yesRow.querySelector('.market-row-value');
        if (yesVal) yesVal.classList.add('text-profit');
        card.appendChild(yesRow);

        const noRow = buildMarketRow('Polymarket NO', formatUSD(d.polymarket_no_price));
        const noVal = noRow.querySelector('.market-row-value');
        if (noVal) noVal.classList.add('text-loss');
        card.appendChild(noRow);
      }

      grid.appendChild(card);
    });
  }

  function buildMarketRow(label, value) {
    const row = createElement('div', 'market-row');
    row.appendChild(createElement('span', 'market-row-label', label));
    row.appendChild(createElement('span', 'market-row-value', value));
    return row;
  }

  // -----------------------------------------------------------
  // Equity Curve Chart (TradingView Lightweight Charts)
  // -----------------------------------------------------------

  let chart = null;
  let areaSeries = null;
  let currentRange = 50;

  function initChart() {
    const container = $('#equityChart');
    if (!container || typeof LightweightCharts === 'undefined') return;

    chart = LightweightCharts.createChart(container, {
      width: container.clientWidth,
      height: container.clientHeight,
      layout: {
        background: { type: 'solid', color: '#1E2329' },
        textColor: '#848E9C',
        fontFamily: "'Inter', sans-serif",
        fontSize: 11,
      },
      grid: {
        vertLines: { color: 'rgba(255,255,255,0.03)' },
        horzLines: { color: 'rgba(255,255,255,0.03)' },
      },
      crosshair: {
        mode: LightweightCharts.CrosshairMode.Normal,
        vertLine: { color: 'rgba(41,98,255,0.3)', labelBackgroundColor: '#2962FF' },
        horzLine: { color: 'rgba(41,98,255,0.3)', labelBackgroundColor: '#2962FF' },
      },
      rightPriceScale: {
        borderColor: 'rgba(255,255,255,0.06)',
        scaleMargins: { top: 0.1, bottom: 0.1 },
      },
      timeScale: {
        borderColor: 'rgba(255,255,255,0.06)',
        timeVisible: true,
        secondsVisible: false,
      },
      handleScroll: { vertTouchDrag: false },
    });

    areaSeries = chart.addSeries(
      LightweightCharts.AreaSeries,
      {
        topColor: 'rgba(14, 203, 129, 0.28)',
        bottomColor: 'rgba(14, 203, 129, 0.02)',
        lineColor: '#0ECB81',
        lineWidth: 2,
        priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
      }
    );

    // Handle resize
    const resizeObserver = new ResizeObserver(function () {
      if (chart) {
        chart.applyOptions({
          width: container.clientWidth,
          height: container.clientHeight,
        });
      }
    });
    resizeObserver.observe(container);

    // Range buttons
    $$('.btn-sm[data-range]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        $$('.btn-sm[data-range]').forEach(function (b) { b.classList.remove('active'); });
        btn.classList.add('active');
        currentRange = parseInt(btn.dataset.range, 10) || 200;
        renderChart();
      });
    });
  }

  function renderChart() {
    if (!areaSeries) return;

    const history = state.equityHistory;
    if (!history.length) return;

    const sliced = history.slice(-currentRange);

    const data = sliced.map(function (item) {
      let time;
      if (item.timestamp) {
        const d = new Date(item.timestamp);
        time = Math.floor(d.getTime() / 1000);
      } else {
        time = 0;
      }
      return {
        time: time,
        value: item.total_capital != null ? item.total_capital : (item.total_equity || 0),
      };
    }).filter(function (d) {
      return d.time > 0;
    });

    // Deduplicate and sort by time
    const seen = {};
    const uniqueData = [];
    data.forEach(function (d) {
      if (!seen[d.time]) {
        seen[d.time] = true;
        uniqueData.push(d);
      }
    });
    uniqueData.sort(function (a, b) { return a.time - b.time; });

    if (uniqueData.length > 0) {
      areaSeries.setData(uniqueData);
      chart.timeScale().fitContent();
    }
  }

  // -----------------------------------------------------------
  // SSE (Server-Sent Events)
  // -----------------------------------------------------------

  function connectSSE() {
    let eventSource;
    try {
      eventSource = new EventSource('/api/events/stream');
    } catch {
      console.warn('[SSE] EventSource not supported or failed to connect');
      return;
    }

    eventSource.addEventListener('portfolio_update', function (e) {
      try {
        const data = JSON.parse(e.data);
        state.portfolio = data;
        renderPortfolio();
      } catch { /* ignore parse errors */ }
    });

    eventSource.addEventListener('trader_update', function (e) {
      try {
        const data = JSON.parse(e.data);
        if (Array.isArray(data)) {
          state.traders = data;
        } else {
          // Single trader update — merge into existing list (immutably)
          const idx = state.traders.findIndex(function (t) { return t.trader_id === data.trader_id; });
          if (idx >= 0) {
            const updated = [...state.traders];
            updated[idx] = data;
            state.traders = updated;
          } else {
            state.traders = [...state.traders, data];
          }
        }
        renderTraders();
      } catch { /* ignore */ }
    });

    eventSource.addEventListener('trade_executed', function (e) {
      try {
        const data = JSON.parse(e.data);
        state.trades = [data, ...state.trades].slice(0, 50);

        // Incremental DOM insert instead of full rebuild
        const tbody = $('#tradesBody');
        if (tbody) {
          // Remove empty-row placeholder if present
          const emptyRow = tbody.querySelector('.empty-row');
          if (emptyRow) emptyRow.remove();

          const newRow = buildTradeRow(data);
          const isBuy = (data.side || '').toLowerCase() === 'buy';
          newRow.classList.add(isBuy ? 'flash-profit' : 'flash-loss');
          tbody.insertBefore(newRow, tbody.firstChild);
          renderedTradeKeys.add(tradeKey(data));

          // Trim excess rows beyond 50
          while (tbody.children.length > 50) {
            const removed = tbody.removeChild(tbody.lastChild);
            if (removed.dataset && removed.dataset.tradeKey) {
              renderedTradeKeys.delete(removed.dataset.tradeKey);
            }
          }

          const count = $('#tradeCount');
          if (count) count.textContent = String(state.trades.length);
        }
      } catch { /* ignore */ }
    });

    eventSource.addEventListener('monitoring_pulse', function (e) {
      try {
        const data = JSON.parse(e.data);
        if (data.portfolio) {
          state.portfolio = data.portfolio;
          renderPortfolio();
        }
        if (data.risk) {
          state.risk = data.risk;
          renderRisk();
        }
      } catch { /* ignore */ }
    });

    // Generic message handler for any event type
    eventSource.onmessage = function (e) {
      try {
        const data = JSON.parse(e.data);
        if (data.type === 'portfolio_update' && data.data) {
          state.portfolio = data.data;
          renderPortfolio();
        }
      } catch { /* ignore */ }
    };

    eventSource.onerror = function () {
      console.warn('[SSE] Connection error, will auto-reconnect');
    };
  }

  // -----------------------------------------------------------
  // Polling (backup)
  // -----------------------------------------------------------

  function startPolling() {
    setInterval(async function () {
      const [portfolio, risk, traders, health] = await Promise.all([
        apiFetch('/api/portfolio'),
        apiFetch('/api/risk'),
        apiFetch('/api/traders'),
        apiFetch('/api/health'),
      ]);

      if (portfolio) {
        state.portfolio = portfolio;
        renderPortfolio();
      }
      if (risk) {
        state.risk = risk;
        renderRisk();
      }
      if (traders) {
        state.traders = traders;
        renderTraders();
      }
      if (health) {
        state.health = health;
        renderHealth();
      }
    }, 10000);

    // Less frequent: trades, decisions, history, market
    setInterval(async function () {
      const [trades, decisions, history] = await Promise.all([
        apiFetch('/api/trades?limit=50'),
        apiFetch('/api/director/decisions?limit=20'),
        apiFetch('/api/portfolio/history?limit=200'),
      ]);

      if (trades) {
        state.trades = Array.isArray(trades) ? trades : [];
        renderTrades();
      }
      if (decisions) {
        state.decisions = Array.isArray(decisions) ? decisions : [];
        renderDirector();
      }
      if (history) {
        state.equityHistory = Array.isArray(history) ? history : [];
        renderChart();
      }

      fetchMarketData(state.traders);
    }, 30000);
  }

  // -----------------------------------------------------------
  // Clock
  // -----------------------------------------------------------

  function startClock() {
    function tick() {
      const now = new Date();
      const clockEl = $('#clock');
      if (clockEl) {
        clockEl.textContent = now.toLocaleTimeString('en-US', {
          hour12: false,
          hour: '2-digit',
          minute: '2-digit',
          second: '2-digit',
        }) + ' ' + Intl.DateTimeFormat().resolvedOptions().timeZone.split('/').pop();
      }
    }
    tick();
    setInterval(tick, 1000);
  }

  // -----------------------------------------------------------
  // Directive Input
  // -----------------------------------------------------------

  function initDirective() {
    const input = $('#directiveInput');
    const sendBtn = $('#directiveSend');
    const responseEl = $('#directiveResponse');

    async function send() {
      const text = (input.value || '').trim();
      if (!text) return;

      sendBtn.disabled = true;
      sendBtn.textContent = '...';
      input.disabled = true;

      try {
        const res = await fetch('/api/director/directive', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: text }),
        });
        const data = await res.json();
        responseEl.classList.add('show');
        if (data.acknowledged) {
          responseEl.textContent = 'Directive acknowledged at ' +
            new Date().toLocaleTimeString('en-US', { hour12: false });
          responseEl.style.color = '#0ECB81';
        } else {
          responseEl.textContent = 'Error: ' + (data.error || 'Unknown error');
          responseEl.style.color = '#F6465D';
        }
        input.value = '';
      } catch (err) {
        responseEl.classList.add('show');
        responseEl.textContent = 'Failed to send: ' + err.message;
        responseEl.style.color = '#F6465D';
      } finally {
        sendBtn.disabled = false;
        sendBtn.textContent = 'SEND';
        input.disabled = false;
        input.focus();

        setTimeout(function () {
          responseEl.classList.remove('show');
          responseEl.textContent = '';
        }, 5000);
      }
    }

    sendBtn.addEventListener('click', send);
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') send();
    });
  }

  // -----------------------------------------------------------
  // Initialization
  // -----------------------------------------------------------

  document.addEventListener('DOMContentLoaded', function () {
    startClock();
    initChart();
    initDirective();
    fetchAll();
    connectSSE();
    startPolling();
  });

})();
