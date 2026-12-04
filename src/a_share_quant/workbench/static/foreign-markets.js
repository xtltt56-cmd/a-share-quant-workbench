"use strict";
(() => {
  if (selectedMarket === "CN") return;

  const view = $("foreign-view");
  const search = $("security-search-dialog");
  const searchInput = $("security-query");
  const detail = $("foreign-stock-dialog");
  const detailNote = $("foreign-stock-note");
  const favoriteButton = $("foreign-stock-favorite");
  const stockRefresh = $("foreign-stock-refresh");
  const catalogRefresh = $("refresh-security-catalog");
  const searchPager = $("foreign-search-pagination");
  const searchPrevious = $("foreign-search-previous");
  const searchNext = $("foreign-search-next");
  const refreshButton = $("refresh");
  refreshButton.lastChild.textContent = "刷新日选";
  const marketName = $("market-switch").selectedOptions[0].textContent.slice(0, -2);
  let data, page, current, foreignChart, loading = false;
  let detailVersion = 0;
  let mutationVersion = 0;
  let quotes, loadingQuotes = false;
  let account, preview;
  let validation, validationPending = false, validationError = "";
  let searchVersion = 0, searchTimer, searchData, chooseLedgerStock = false;
  let detailTimer, detailData, chartBars;
  let disclosureTimer, disclosureVersion = 0;
  const riskLabels = {RISK:"重大事项", REVIEW:"需人工复核", CHECKED:"公告已核验",
    PARTIAL:"部分覆盖", NOT_CHECKED:"未核验"};
  window.foreignAgentStocks = () => {
    const rows = [...(data?.pool || []), ...(data?.favorites || []).filter(row => row.active)];
    return [...new Map(rows.map(row => [row.symbol, row])).values()];
  };

  function endpoint(action, symbol, listingId) {
    const query = new URLSearchParams({market:selectedMarket});
    if (symbol) query.set("symbol", symbol);
    if (listingId) query.set("listing_id", listingId);
    return "/api/foreign/" + action + "?" + query;
  }

  function stock(x) {
    return '<button class="stock-button" data-foreign-symbol="' + esc(x.symbol)
      + '" data-listing-id="' + esc(x.listing_id || "") + '">'
      + esc(x.name) + '<small>' + esc([x.symbol, x.exchange, x.currency,
        x.active === false ? "已移出名录" : ""].filter(Boolean).join(" · ")) + '</small></button>';
  }

  function panel(title, content, subtitle = "") {
    return '<article class="panel"><div class="panel-heading"><div><h2>' + esc(title)
      + '</h2>' + (subtitle ? '<p>' + esc(subtitle) + '</p>' : '') + '</div></div>'
      + content + '</article>';
  }

  function price(value, currency = data?.currency) {
    return present(value) ? number(value, selectedMarket === "HK" ? 3 : 2) + " " + currency : "—";
  }

  function quoteTime(timestamp) {
    return new Date(timestamp).toLocaleString("zh-CN", {
      timeZone: selectedMarket === "US" ? "America/New_York" : "Asia/Hong_Kong",
      month:"2-digit", day:"2-digit", hour:"2-digit", minute:"2-digit", second:"2-digit", hour12:false,
    });
  }

  function referenceRange(plan) {
    return plan?.state === "RESEARCH_REFERENCE"
      ? price(plan.entry_lower, plan.currency) + " – " + price(plan.entry_upper, plan.currency)
      : "暂无";
  }

  function candidatePanel(limit) {
    const historical = !data.candidates.length && data.historical_candidates.length > 0;
    const candidates = historical ? data.historical_candidates : data.candidates;
    const coverage = data.coverage + "/" + data.pool.length + " 只满足 61 个连续交易日日线";
    const title = historical ? "历史日选回看" : "本市场日选";
    if (!candidates.length) return panel(title,
      empty(data.fresh ? "覆盖率不足 80%，等待更多有效日线" : "等待目标交易日日线"), coverage);
    const rows = candidates.slice(0, limit).map((x, i) => [
      String(i + 1), stock(x), number(x.score), number(x.ret20 * 100) + "%",
      number(x.ret60 * 100) + "%", number(x.volatility20 * 100) + "%", esc(price(x.close)),
      esc(referenceRange(x.price_guidance)),
      esc(riskLabels[x.risk_level] || "未核验"),
    ]);
    return panel(title,
      '<div class="table-scroll">' + table(
        ["排名", "股票", "样本内研究分数", "20日涨跌", "60日涨跌", "20日波动", "日线收盘",
          "研究价格区间", "公告"], rows
      ) + '</div>',
      coverage + " · 复权收益和波动率排序 · " + (historical ? "历史数据截至 " : "数据截至 ")
        + data.as_of + " · 对应下个交易日 " + candidates[0].next_session);
  }

  function poolPanel() {
    const rows = data.pool.map(x => [stock(x), x.eligible ? "已纳入" : "历史窗口不足",
      esc(data.symbol_errors[x.symbol] || "—")]);
    return '<details class="help"><summary>查看研究样本和数据缺口</summary>'
      + table(["股票", "排名资格", "最近刷新问题"], rows) + '</details>';
  }

  function render(nextPage) {
    const enteredMonitor = nextPage === "monitor" && page !== "monitor";
    const enteredModels = nextPage === "models" && page !== "models";
    page = nextPage;
    if (enteredMonitor) loadQuotes();
    if (enteredModels) loadValidation();
    $("page-subtitle").textContent = marketName + " · 本市场日线研究";
    if (!data) {
      view.innerHTML = empty("正在读取市场数据");
      return;
    }
    const status = data.running ? "正在刷新"
      : data.error ? "刷新失败"
      : data.fresh ? "日线已更新"
      : data.as_of ? "日线过期" : "待刷新";
    $("connection").className = "connection " + (status === "日线已更新" ? "good" : "warn");
    $("connection").textContent = [data.name, data.session, status].join(" · ");
    $("top-cutoff").textContent = data.as_of ? "日线 " + data.as_of : "日线待补齐";
    refreshButton.disabled = data.running;
    if (page === "overview") {
      view.innerHTML = '<div class="stats">'
        + stat("日线状态", status, "目标 " + data.expected)
        + stat("日选候选", data.candidates.length + " 只", "研究样本 " + data.pool.length + " 只")
        + stat("我的自选", data.favorites.length + " 只", data.currency)
        + stat("数据来源", data.source, "最近完整日线 " + (data.as_of || "暂无"))
        + '</div>' + candidatePanel(10);
    } else if (page === "daily") {
      view.innerHTML = candidatePanel(data.pool.length) + poolPanel();
    } else if (page === "watchlist" || page === "monitor") {
      const monitor = page === "monitor";
      const rows = data.favorites.map(x => {
        const quote = x.active ? quotes?.quotes[x.symbol] : undefined;
        return [
        stock(x), esc(price(x.bar?.close, x.currency)), esc(x.bar?.date || "暂无"),
        ...(monitor ? [quote ? esc(price(quote.price, x.currency)) : "—", quote
          ? esc(quoteTime(quote.timestamp) + (quote.fresh ? "" : " · 已过期")) : "暂无"] : []),
        esc(riskLabels[x.risk_level] || "未核验"),
        '<button type="button" data-foreign-remove="' + esc(x.symbol)
          + '" data-listing-id="' + esc(x.listing_id) + '">移除</button>',
        ];
      });
      const headers = ["股票", "最近收盘", "交易日",
        ...(monitor ? ["最近成交", "行情时间（市场当地）"] : []), "公告", "操作"];
      const quoteNote = quotes ? [
        quotes.coverage, "有效报价 " + (quotes.fresh_count || 0) + "/" + (quotes.requested || rows.length),
        quotes.maximum_age_seconds ? "时效阈值 " + quotes.maximum_age_seconds + " 秒" : "",
        quotes.request_elapsed_ms == null ? "" : "源请求 " + quotes.request_elapsed_ms + " 毫秒",
        quotes.status === "DEGRADED" ? "覆盖不足" : "",
        quotes.notice_zh,
      ].filter(Boolean).join(" · ") : "正在核验盘中数据";
      view.innerHTML = panel(monitor ? "自选行情观察" : "自选股票",
        '<div class="toolbar"><button type="button" data-foreign-search>添加股票</button></div>'
          + (rows.length ? '<div class="table-scroll">' + table(headers, rows) + '</div>'
                         : empty("暂无" + data.name + "自选")),
        monitor ? [quotes?.source, quoteNote].filter(Boolean).join(" · ")
          : data.source + " · 收盘数据");
    } else if (page === "holdings") {
      renderHoldings();
    } else if (page === "models") {
      renderValidation();
    } else if (page === "system") {
      const settings = data.market === "US"
        ? '<p>可直接使用新浪财经。若有 Alpaca Basic 免费账户，可在本机 <code>.env</code> 中设置 '
          + '<code>APCA_API_KEY_ID</code> 和 <code>APCA_API_SECRET_KEY</code>，将下次刷新改为 SIP 历史日线，'
          + '并启用 IEX 单交易所监控。</p>'
        : '<p>新浪财经提供原始港股日线和前复权因子。</p>';
      view.innerHTML = panel("市场数据",
        def("行情来源", data.source) + def("计价币种", data.currency)
        + def("下次刷新来源", data.next_source)
        + def("最近完整交易日", data.as_of) + def("应有交易日", data.expected)
        + def("最近刷新", time(data.updated_at))
        + def("后台任务", data.refresh?.notice_zh)
        + def("重试次数", data.refresh?.attempts == null ? null
          : data.refresh.attempts + "/" + data.refresh.maximum_attempts)
        + def("下次重试", data.refresh?.next_retry_at ? time(data.refresh.next_retry_at) : null)
        + settings
        + '<p><a href="#agent-settings">分析助手设置 →</a></p>')
        + panel("免费数据覆盖", marketDataCoverageTable(data.market)) + poolPanel();
    }
    if (search.open) renderSearch();
    if (detail.open) updateFavorite();
  }

  function percent(value) {
    return present(value) ? number(value * 100, 2) + "%" : "—";
  }

  function renderValidation() {
    const report = validation?.replay;
    const observed = validation?.observations;
    const frozen = validation?.frozen_reports;
    const strategyNames = {score:"现行评分 · 前 5 只", equal:"样本内等权", momentum:"60 日动量 · 前 5 只"};
    const rows = report ? Object.entries(report.reports).flatMap(([horizon, result]) =>
      Object.entries(result.summary).map(([strategy, metrics]) => [
        horizon + " 日", strategyNames[strategy], String(result.tested), String(result.skipped),
        percent(metrics.net_return), percent(metrics.max_drawdown),
        result.tested ? String(metrics.up_windows) + "/" + result.tested : "—",
      ])
    ) : [];
    const frozenRows = (frozen?.reports || []).flatMap(result =>
      Object.entries(result.summary).map(([strategy, metrics]) => [
        esc(result.source), esc(result.version), result.horizon + " 日", strategyNames[strategy],
        String(result.cost_bps_per_side), String(result.tested), String(result.overlaps),
        String(result.due), String(result.waiting),
        percent(metrics.net_return), percent(metrics.max_drawdown),
      ])
    );
    const recent = (observed?.latest || []).map(row => [
      esc(row.as_of), esc(row.entry + " → " + row.exit), String(row.horizon),
      esc((row.baskets?.score || []).join("、")),
      row.outcomes ? "已核算" : row.exit <= data.expected
        ? esc({DATA_SOURCE_CHANGED:"等待原行情源", LISTING_CHANGED:"需核对证券身份",
          MISSING_OUTCOME_BARS:"到期区间日线不完整", CALENDAR_UNAVAILABLE:"日历覆盖不足"}
          [row.pending_reason] || "等待到期核对") : "等待到期",
      percent(row.outcomes?.score), percent(row.outcomes?.equal), percent(row.outcomes?.momentum),
    ]);
    const run = '<div class="toolbar"><button type="button" id="foreign-validation-run"'
      + (validationPending ? " disabled" : "") + '>'
      + (validationPending ? "正在读取或计算" : "运行历史回放") + '</button></div>';
    view.innerHTML = panel("评分规则",
      '<p>20 日复权涨跌占 45%，60 日复权涨跌占 35%，20 日低波动占 20%。按'
      + '本市场研究样本做百分位排序。模型状态为研究观察。</p>',
      validation?.version || "日线规则")
      + panel("当前样本历史回放", run
        + (validationError ? '<p role="status">' + esc(validationError) + '</p>' : "")
        + (report ? '<p>' + esc([report.source, "日线截至 " + report.as_of,
          "单边成本 " + report.cost_bps_per_side + " 基点", report.execution,
          validation.replay_current ? "" : "使用上一批次日线"].filter(Boolean).join(" · ")) + '</p>'
          + '<div class="table-scroll">' + table(["持有", "方案", "有效窗口", "跳过窗口",
            "累计净收益", "窗口末最大回撤", "盈利窗口"], rows) + '</div>'
          : empty("刷新日选后可运行回放"))
        + '<p class="muted">样本来自当前名单，有幸存者偏差。各持有期用互不重叠的窗口，'
        + '有缺口的窗口跳过，回撤按窗口末计算。回放使用假设成本和日线成交价，不代表实盘表现。</p>')
      + panel("有同期名录证据的前瞻结果",
        '<p>开盘前锁定样本成员、名录日期和行情快照指纹。按模型、行情源和假设成本分别核算，'
        + '已结算的同持有期窗口按时间顺序去除重叠。</p>'
        + (frozenRows.length ? '<div class="table-scroll">' + table(["行情源", "模型", "持有",
          "方案", "单边成本（基点）", "有效窗口", "跳过重叠", "到期待核对", "等待到期",
          "累计净收益", "窗口末最大回撤"], frozenRows) + '</div>'
          : empty("等待开盘前锁定带同期名录证据的样本")),
        frozen?.verified_input_days ? "已锁定 " + frozen.verified_input_days + " 个数据日" : "")
      + panel("前瞻观察", observed
        ? '<div class="stats">' + stat("已锁定", observed.recorded) + stat("已核算", observed.settled)
          + stat("等待到期", observed.waiting) + stat("待复核", observed.needs_review)
          + stat("错过锁定", observed.missed_sessions) + '</div>'
          + (observed.recent_gaps?.length ? '<p class="muted">近期缺口 '
            + esc(observed.recent_gaps.join("、")) + '</p>' : "")
          + (recent.length ? '<div class="table-scroll">' + table(["数据日", "核算区间", "持有天数",
            "评分前 5", "状态", "评分净收益", "等权净收益", "动量净收益"], recent) + '</div>'
            : empty("等待下一交易日开盘前取得完整候选"))
          + (validation.observation_notice ? '<p role="status">' + esc(validation.observation_notice) + '</p>' : "")
        : empty("正在读取前瞻记录"), "开盘前锁定，收盘后按同一数据源核算。5 日和 20 日记录可能重叠。");
    $("foreign-validation-run").onclick = () => loadValidation(true);
  }

  async function loadValidation(replay = false) {
    if (validationPending) return;
    validationPending = true;
    validationError = "";
    if (replay && data && page === "models") renderValidation();
    try {
      validation = replay
        ? await api(endpoint("validation-replay"), {}, "foreign-markets")
        : await api(endpoint("validation"));
    } catch (error) {
      validationError = error.message;
    } finally {
      validationPending = false;
      if (data && page === "models") renderValidation();
    }
  }

  async function loadMarket() {
    if (loading) return;
    loading = true;
    const version = mutationVersion;
    try {
      const result = await api(endpoint("state"));
      if (version !== mutationVersion) return;
      if (JSON.stringify(data) !== JSON.stringify(result)) {
        data = result;
        render(page);
        document.dispatchEvent(new Event("quant:state-updated"));
      }
      const message = data.error || (!data.network ? "当前使用离线模式，可查看本地已保存的日线" : "");
      $("alert").textContent = message;
    } catch (error) {
      $("connection").textContent = marketName + " · 读取失败";
      $("alert").textContent = error.message;
      if (!data) view.innerHTML = empty("市场服务暂不可用");
    } finally {
      loading = false;
    }
  }

  async function loadQuotes() {
    if (loadingQuotes) return;
    loadingQuotes = true;
    const version = mutationVersion;
    try {
      const result = await api(endpoint("quotes"));
      if (version === mutationVersion) quotes = result;
    } catch {
      quotes = {quotes:{}, notice_zh:"盘中行情读取失败"};
    } finally {
      loadingQuotes = false;
      if (page === "monitor" && data) render(page);
    }
  }

  function renderHoldings() {
    if (!view.querySelector("#foreign-ledger")) {
      view.innerHTML = '<div id="foreign-account-summary"></div>'
        + panel("登记资金或已完成成交", `
          <form id="foreign-ledger">
            <div class="form-grid">
              <label>记录类型<select name="action">
                <option value="deposit">入金</option><option value="buy">买入</option>
                <option value="sell">卖出</option>
              </select></label>
              <label>当地日期<input name="date" type="date" required></label>
              <label data-deposit>入金金额（${esc(data.currency)}）<input name="amount" inputmode="decimal"></label>
              <label data-fill hidden>股票<select name="symbol">
                ${data.pool.map(x => '<option value="' + esc(x.symbol) + '" data-listing-id="'
                  + esc(x.listing_id) + '">' + esc(x.symbol + " " + x.name) + '</option>').join("")}
              </select><button type="button" data-foreign-ledger-search>从名录挑选</button></label>
              <label data-fill hidden>股数<input name="quantity" inputmode="numeric"></label>
              <label data-fill hidden>成交单价（${esc(data.currency)}）<input name="price" inputmode="decimal"></label>
              <label data-fill hidden>实付总费用（${esc(data.currency)}）<input name="fee" inputmode="decimal" value="0"></label>
            </div>
            <div class="toolbar">
              <button type="submit">预览记录</button>
              <button type="button" id="foreign-ledger-confirm" class="primary" hidden>确认记账</button>
            </div>
          </form>
          <div id="foreign-ledger-preview" role="status"></div>`)
        + panel("导入 " + data.currency + " 账本 CSV", `
          <form id="foreign-ledger-import">
            <p class="muted">采用本表头和市场当地日期。每个外部成交编号须对应一笔记录。
            新记录的日期须从当前账本最后一日开始。</p>
            <a download="foreign-ledger-template.csv"
               href="data:text/csv;charset=utf-8,external_id,action,date,symbol,quantity,price,fee,amount%0A">
              下载 CSV 模板</a>
            <label>成交文件<input name="file" type="file" accept=".csv,text/csv" required></label>
            <div class="toolbar">
              <button type="submit">预览 CSV</button>
              <button type="button" class="primary" id="foreign-ledger-import-confirm" hidden>
                确认导入</button>
            </div>
          </form>
          <div id="foreign-ledger-import-status" role="status"></div>`);
      const form = $("foreign-ledger");
      form.elements.date.value = account?.today || "";
      form.elements.action.onchange = () => {
        const deposit = form.elements.action.value === "deposit";
        form.querySelector("[data-deposit]").hidden = !deposit;
        form.querySelectorAll("[data-fill]").forEach(label => { label.hidden = deposit; });
      };
      form.oninput = clearPreview;
      form.onsubmit = event => {
        event.preventDefault();
        action(event.submitter, async () => {
          clearPreview();
          const fields = Object.fromEntries(new FormData(form));
          const body = {id:crypto.randomUUID(), ...fields};
          if (fields.action !== "deposit") {
            body.listing_id = form.elements.symbol.selectedOptions[0]?.dataset.listingId || "";
          }
          const result = await api(endpoint("ledger-preview"), body, "foreign-markets");
          if (!form.isConnected
              || JSON.stringify(fields) !== JSON.stringify(Object.fromEntries(new FormData(form)))) return;
          preview = body;
          $("foreign-ledger-confirm").hidden = false;
          const info = [def("记账后可用资金", cash(result.cash)), def("待结算资金", cash(result.pending))];
          if (result.event.action !== "deposit") info.unshift(
            def("预计交收日", result.event.settles_on || "交收日待核对"));
          if (result.board_lot && data.market === "HK") {
            info.push(def("每手股数 · 名录 " + result.board_lot_as_of, result.board_lot));
            if (result.event.quantity % result.board_lot) info.push(def("成交数量", "包含碎股"));
          }
          if (result.levies && Object.keys(result.levies).length) {
            info.push('<p class="muted">按当前港交所名录估计的交易费用分项。记账使用上方填写的实际总费用。</p>');
            info.push(...Object.entries(result.levies).map(([name, amount]) => def(name, cash(amount))));
          }
          $("foreign-ledger-preview").innerHTML = info.join("");
        }, "foreign-ledger-preview");
      };
      $("foreign-ledger-confirm").onclick = event => action(event.currentTarget, async () => {
        if (!preview) return;
        account = await api(endpoint("ledger-record"), preview, "foreign-markets");
        if (!form.isConnected) return;
        clearPreview();
        renderHoldings();
        $("foreign-ledger-preview").textContent = "已保存到" + marketName + "本地账本";
      }, "foreign-ledger-preview");
      bindLedgerImport();
      loadAccount();
    }
    if (!account) {
      $("foreign-account-summary").innerHTML = empty("正在读取本机账本");
      return;
    }
    const rows = account.positions.map(x => [
      stock(x), String(x.quantity), String(x.available), esc(price(x.average)),
      esc(x.bar ? price(x.bar.close) + " · " + x.bar.date
        + (x.bar.date === x.expected ? "" : " · 历史") : "暂无"),
      esc(x.active && x.bar ? cash(x.bar.close * x.quantity - Number(x.cost)) : "暂无"),
      esc(x.price_guidance?.state === "RESEARCH_REFERENCE"
        ? price(x.price_guidance.protection_price, x.currency) : "暂无"),
      esc(riskLabels[x.risk_level] || "未核验"),
    ]);
    const history = account.history.map(x => [
      esc(x.date), {buy:"买入", sell:"卖出", deposit:"入金"}[x.action],
      esc(x.symbol || "—"), esc(x.quantity ?? "—"), esc(cash(x.notional || x.amount)),
      esc(x.fee ? cash(x.fee) : "—"),
      esc(x.settles_on || (x.action === "sell" ? "待核对" : "—")),
      (x.action === "sell" ? settlementButton(x.id, x.symbol, x.date) + " " : "")
        + '<button type="button" data-correction-id="' + esc(x.id) + '">更正记录</button>'
        + (x.correction ? '<small class="muted"> ' + esc(x.correction.reason) + '</small>' : ""),
    ]);
    const reviews = (account.settlement_review || []).map(x => [
      esc(x.date), esc(x.symbol), esc(x.original || "未知"), esc(x.estimate || "待核对"),
      settlementButton(x.id, x.symbol, x.date),
    ]);
    $("foreign-account-summary").innerHTML = '<div class="stats">'
      + stat("已结算可用资金", cash(account.cash))
      + stat("待结算卖出款", cash(account.pending))
      + stat("已实现盈亏", cash(account.realized))
      + stat("持仓记录", account.positions.length + " 只") + '</div>'
      + panel("本机账本持仓", rows.length ? '<div class="table-scroll">'
        + table(["股票", "数量", "可卖数量", "平均成本", "最近收盘", "未实现盈亏",
          "日线失效参考", "公告"], rows)
        + '</div>' : empty("暂无" + data.name + "持仓记录"), "盈亏按最近可用的日线收盘估算")
      + (history.length ? panel("最近记录", '<div class="table-scroll">'
        + table(["日期", "类型", "证券", "股数", "成交金额", "实付费用", "交收日", "操作"], history)
        + '</div>') : "")
      + (reviews.length ? panel("交收差异", '<div class="table-scroll">'
        + table(["成交日", "股票", "原交收日", "修订估计", "操作"], reviews)
        + '</div>', "待核对 " + account.settlement_review_count + " 笔") : "");
  }

  function bindLedgerImport() {
    const form = $("foreign-ledger-import");
    const confirm = $("foreign-ledger-import-confirm");
    const feedback = "foreign-ledger-import-status";
    let proposal;
    const clear = () => { proposal = null; confirm.hidden = true; $(feedback).textContent = ""; };
    form.elements.file.onchange = clear;
    form.onsubmit = event => {
      event.preventDefault();
      action(event.submitter, async () => {
        clear();
        const file = form.elements.file.files[0];
        if (!file || file.size > 64 * 1024) throw new Error("请选择 64 KB 内的 UTF-8 CSV");
        const csv = await file.text();
        const result = await api(endpoint("ledger-import-preview"), {csv}, "foreign-markets");
        if (!form.isConnected || form.elements.file.files[0] !== file) return;
        proposal = {csv, token:result.token};
        confirm.hidden = !result.added;
        $(feedback).textContent = "新增 " + result.added + " 笔 · 重复 " + result.duplicates
          + " 笔 · 导入后可用资金 " + cash(result.account.cash)
          + " · 待交收 " + cash(result.account.pending);
      }, feedback);
    };
    confirm.onclick = () => action(confirm, async () => {
      if (!proposal) return;
      const result = await api(endpoint("ledger-import-confirm"), proposal, "foreign-markets");
      if (!form.isConnected) return;
      clear();
      account = result.account;
      renderHoldings();
      $(feedback).textContent = "已导入 " + result.added + " 笔，本次跳过重复 " + result.duplicates + " 笔";
    }, feedback);
  }

  function settlementButton(id, symbol, day) {
    return '<button type="button" data-settlement-id="' + esc(id) + '" data-label="'
      + esc(symbol + " · " + day) + '">核对交收</button>';
  }

  let settlementSelection, settlementPreview;
  const settlementDialog = $("foreign-settlement-dialog");
  const settlementForm = $("foreign-settlement-form");
  const settlementConfirm = $("foreign-settlement-confirm");
  const settlementMessage = $("foreign-settlement-message");
  $("foreign-settlement-close").onclick = () => settlementDialog.close();
  settlementForm.oninput = () => { settlementPreview = null; settlementConfirm.hidden = true; };
  settlementForm.onsubmit = event => {
    event.preventDefault();
    settlementPreview = null;
    settlementConfirm.hidden = true;
    action(event.submitter, async () => {
      const payload = {event_id:settlementSelection, date:settlementForm.elements.date.value};
      const result = await api(endpoint("settlement-preview"), payload, "foreign-markets");
      settlementPreview = {...payload, token:result.token};
      settlementMessage.innerHTML = def("原交收日", result.original)
        + def("修订交收日", result.settles_on)
        + def("修订口径", result.settlement_status === "CONFIRMED" ? "券商实际交收" : "结算日历估计")
        + def("已结算资金", cash(result.before_cash) + " → " + cash(result.cash));
      settlementConfirm.hidden = false;
    }, "foreign-settlement-message");
  };
  settlementConfirm.onclick = event => action(event.currentTarget, async () => {
    account = await api(endpoint("settlement-confirm"), settlementPreview, "foreign-markets");
    settlementDialog.close();
    renderHoldings();
  }, "foreign-settlement-message");
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-settlement-id]");
    if (!button) return;
    settlementSelection = button.dataset.settlementId;
    settlementPreview = null;
    settlementForm.reset();
    settlementConfirm.hidden = true;
    settlementMessage.textContent = button.dataset.label;
    settlementDialog.showModal();
  });

  const correction = $("foreign-correction-dialog");
  const correctionForm = $("foreign-correction-form");
  const correctionConfirm = $("foreign-correction-confirm");
  const correctionStatus = "foreign-correction-status";
  let correctionEntry, correctionProposal;
  const correctionFields = () => correctionEntry.action === "deposit"
    ? ["amount"] : ["quantity", "price", "fee"];
  const invalidateCorrection = () => {
    correctionProposal = null;
    correctionConfirm.hidden = true;
  };
  $("foreign-correction-close").onclick = () => correction.close();
  correctionForm.oninput = invalidateCorrection;
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-correction-id]");
    if (!button) return;
    correctionEntry = account?.history.find(row => row.id === button.dataset.correctionId);
    if (!correctionEntry) return;
    correctionForm.reset();
    invalidateCorrection();
    for (const label of correctionForm.querySelectorAll("[data-kind]")) {
      label.hidden = label.dataset.kind !== (correctionEntry.action === "deposit" ? "deposit" : "trade");
    }
    for (const name of correctionFields()) {
      correctionForm.elements[name].value = correctionEntry[name];
    }
    $("foreign-correction-record").textContent = [correctionEntry.date, correctionEntry.symbol,
      data.currency].filter(Boolean).join(" · ");
    $(correctionStatus).textContent = "";
    correction.showModal();
  });
  correctionForm.onsubmit = event => {
    event.preventDefault();
    invalidateCorrection();
    action(event.submitter, async () => {
      const body = {
        event_id:correctionEntry.id, reason:correctionForm.elements.reason.value,
        values:Object.fromEntries(correctionFields().map(name => [
          name, correctionForm.elements[name].value,
        ])),
      };
      const result = await api(endpoint("ledger-correction-preview"), body, "foreign-markets");
      const current = correctionEntry?.id === body.event_id
        && correctionForm.elements.reason.value === body.reason
        && correctionFields().every(name => correctionForm.elements[name].value === body.values[name]);
      if (!correction.open || !current) return;
      correctionProposal = {...body, token:result.token};
      $(correctionStatus).textContent = "更正后可用资金 " + cash(result.account.cash)
        + " · 待交收 " + cash(result.account.pending);
      correctionConfirm.hidden = false;
    }, correctionStatus);
  };
  correctionConfirm.onclick = () => action(correctionConfirm, async () => {
    if (!correctionProposal) return;
    account = await api(endpoint("ledger-correction-confirm"), correctionProposal, "foreign-markets");
    correction.close();
    renderHoldings();
  }, correctionStatus);

  function cash(value) {
    return number(value, 2) + " " + data.currency;
  }

  function clearPreview() {
    preview = undefined;
    $("foreign-ledger-confirm").hidden = true;
    $("foreign-ledger-preview").textContent = "";
  }

  async function loadAccount() {
    try {
      account = await api(endpoint("account"));
      if (!view.querySelector("#foreign-ledger")) return;
      const date = $("foreign-ledger").elements.date;
      if (!date.value) date.value = account.today;
      renderHoldings();
    } catch (error) {
      if ($("foreign-ledger-preview")) $("foreign-ledger-preview").textContent = error.message;
    }
  }

  function renderSearch() {
    if (!searchData) return;
    const {rows, matches, size, running, as_of:asOf, complete_catalog:complete, error,
      page:resultPage, page_count:pageCount} = searchData;
    searchPager.hidden = pageCount <= 1;
    $("foreign-search-page").textContent = resultPage + " / " + pageCount;
    searchPrevious.disabled = resultPage <= 1;
    searchNext.disabled = resultPage >= pageCount;
    catalogRefresh.hidden = !searchData.network;
    catalogRefresh.disabled = running;
    const scope = complete ? "名录 " + size + " 只 · " + asOf : "暂可查询研究样本";
    $("security-search-status").textContent = [scope,
      searchInput.value.trim() ? "匹配 " + matches + " 只" : "",
      running ? "正在更新名录" : error].filter(Boolean).join(" · ");
    $("security-results").innerHTML = rows.length
      ? table(["股票", chooseLedgerStock ? "登记" : "自选"], rows.map(x => {
        const id = ' data-listing-id="' + esc(x.listing_id) + '"';
        if (chooseLedgerStock) return [esc(x.symbol + " · " + x.name + " · " + x.currency),
          x.currency === data.currency
            ? '<button type="button" data-ledger-symbol="' + esc(x.symbol) + '"' + id + '>选择</button>'
            : "币种与账本不同"];
        return [stock(x), data?.favorites.some(item => item.listing_id === x.listing_id) ? "已添加"
          : '<button type="button" data-foreign-add="' + esc(x.symbol) + '"' + id + '>添加</button>'];
      }))
      : empty(searchInput.value.trim() ? (running ? "正在获取上市名录" : "未找到匹配股票")
                                        : "输入股票代码或名称");
  }

  function searchResults(delay = 150, resultPage = searchData?.page || 1) {
    const query = searchInput.value.trim();
    const version = ++searchVersion;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      try {
        const params = new URLSearchParams({q:query, page:String(resultPage)});
        const result = await api(endpoint("search") + "&" + params.toString());
        if (!search.open || version !== searchVersion) return;
        searchData = result;
        renderSearch();
        if (result.running) searchTimer = setTimeout(() => searchResults(0), 800);
      } catch (error) {
        if (version === searchVersion) $("security-search-status").textContent = error.message;
      }
    }, delay);
  }

  function openSearch(forLedger = false) {
    chooseLedgerStock = forLedger;
    $("security-search-title").textContent = "搜索" + marketName;
    searchInput.value = "";
    searchData = undefined;
    $("security-search-status").textContent = "正在读取证券名录";
    $("security-results").innerHTML = "";
    searchPager.hidden = true;
    search.showModal();
    searchInput.focus();
    searchResults(0);
  }

  function updateFavorite() {
    const added = data?.favorites.some(x => x.listing_id === current?.listingId);
    favoriteButton.textContent = added ? "★ 移除自选" : "☆ 加入自选";
    favoriteButton.dataset.foreignAction = added ? "remove" : "add";
    favoriteButton.disabled = !detailData || (!detailData.active && !added);
  }

  function drawChart(bars) {
    if (!bars.length || !window.echarts) return;
    foreignChart ||= window.echarts.init($("foreign-stock-chart"));
    const days = bars.map(bar => bar.date);
    foreignChart.setOption({
      animation:false,
      tooltip:{trigger:"axis", confine:true},
      grid:[{left:70, right:18, top:16, height:"53%"}, {left:70, right:18, top:"66%", height:"13%"}],
      xAxis:[{type:"category", data:days, axisLabel:{show:false}},
        {type:"category", gridIndex:1, data:days, axisLabel:{color:"#9aaac0"}}],
      yAxis:[{scale:true, axisLabel:{color:"#9aaac0"}}, {gridIndex:1, axisLabel:{show:false}}],
      dataZoom:[
        {type:"inside", xAxisIndex:[0, 1]},
        {type:"slider", xAxisIndex:[0, 1], height:18, bottom:6,
          startValue:days[Math.max(0, days.length - 120)], end:100},
      ],
      series:[
        {name:"不复权日 K 线", type:"candlestick", data:bars.map(x => [x.open, x.close, x.low, x.high])},
        {name:"成交量", type:"bar", xAxisIndex:1, yAxisIndex:1, data:bars.map(x => x.volume)},
      ],
    });
  }

  function openStock(symbol, listingId) {
    if (search.open) search.close();
    current = {symbol, listingId};
    detailData = undefined;
    chartBars = undefined;
    disclosureVersion++;
    clearTimeout(disclosureTimer);
    detailVersion++;
    $("foreign-stock-title").textContent = symbol;
    $("foreign-stock-meta").textContent = "";
    detailNote.textContent = "读取日线中…";
    $("foreign-stock-score").textContent = "读取评分依据";
    stockRefresh.hidden = true;
    $("foreign-stock-agent").hidden = true;
    $("foreign-disclosure-status").textContent = "等待确认证券";
    $("foreign-disclosures").textContent = "";
    delete $("foreign-disclosures").dataset.forListing;
    $("foreign-stock-guidance").textContent = "等待日线数据";
    $("foreign-disclosure-refresh").disabled = true;
    updateFavorite();
    detail.showModal();
    loadStock();
  }

  async function loadStock(force = false) {
    const version = ++detailVersion;
    clearTimeout(detailTimer);
    try {
      const {symbol, listingId} = current;
      const quote = force
        ? await api(endpoint("history-refresh"), {symbol, listing_id:listingId || ""}, "foreign-markets")
        : await api(endpoint("security", symbol, listingId));
      if (version !== detailVersion || !detail.open) return;
      current.listingId = quote.listing_id;
      detailData = quote;
      const agent = $("foreign-stock-agent");
      agent.hidden = !quote.active;
      agent.dataset.agentStock = quote.symbol;
      agent.dataset.listingId = quote.listing_id;
      agent.dataset.stockName = quote.name;
      $("foreign-stock-title").textContent = quote.name + " · " + quote.symbol;
      $("foreign-stock-meta").textContent = [quote.exchange, quote.currency,
        quote.research_sample ? "日选研究样本" : "未纳入日选样本"].join(" · ");
      const ranked = [...(data?.candidates || []), ...(data?.historical_candidates || [])]
        .find(candidate => candidate.listing_id === quote.listing_id);
      $("foreign-stock-score").innerHTML = quote.research_sample
        ? scoreExplanation(ranked, ranked?.score)
        : '<p class="muted">该证券未纳入当前日选研究样本。</p>';
      const last = quote.bars.at(-1);
      const priceInfo = last ? quote.source + " · 截至 " + last.date + " · 收盘 "
        + price(last.close, quote.currency) + " · " + quote.bars.length + " 根日线" : "";
      const stale = last && last.date < quote.expected ? "缓存日期早于最近交易日 " + quote.expected : "";
      detailNote.textContent = [priceInfo, stale, quote.notice].filter(Boolean).join(" · ");
      const plan = quote.price_guidance;
      $("foreign-stock-guidance").innerHTML = (plan?.state === "RESEARCH_REFERENCE"
        ? def("参考区间", referenceRange(plan))
          + def("失效参考", price(plan.invalidation_price, plan.currency))
          + def("参考交易日", plan.valid_for) : "")
        + '<p class="muted">' + esc(plan?.notice_zh || "暂无价格参考") + '</p>';
      if (quote.board_lot_as_of && quote.board_lot) {
        detailNote.textContent += " · 每手 " + quote.board_lot + " 股（港交所 " + quote.board_lot_as_of + "）";
      }
      const latest = quote.quote;
      detailNote.textContent += latest
        ? " · " + latest.coverage + " " + price(latest.price, quote.currency) + " · " + quoteTime(latest.timestamp)
        : " · 暂无已核验的盘中快照";
      updateFavorite();
      stockRefresh.hidden = !quote.active || quote.status === "offline";
      stockRefresh.disabled = quote.status === "loading";
      const nextBars = JSON.stringify(quote.bars);
      if (nextBars !== chartBars) {
        drawChart(quote.bars);
        chartBars = nextBars;
      }
      if ($("foreign-disclosures").dataset.forListing !== quote.listing_id) {
        $("foreign-disclosures").dataset.forListing = quote.listing_id;
        loadDisclosures();
      }
      if (quote.status === "loading") detailTimer = setTimeout(loadStock, 700);
    } catch (error) {
      if (version === detailVersion) {
        detailNote.textContent = error.message;
        stockRefresh.disabled = false;
      }
    }
  }

  async function loadDisclosures(force = false) {
    const selected = current;
    const version = ++disclosureVersion;
    const refresh = $("foreign-disclosure-refresh");
    clearTimeout(disclosureTimer);
    disclosureTimer = null;
    refresh.disabled = true;
    try {
      const {symbol, listingId} = selected;
      const payload = {symbol, listing_id:listingId};
      const result = force
        ? await api(endpoint("disclosures-refresh"), payload, "foreign-markets")
        : await api(endpoint("disclosures", symbol, listingId));
      if (version !== disclosureVersion || !detail.open) return;
      const states = {loading:"正在核验公告", stale:"上次核验已过期", error:"本次核验失败",
        busy:"核验队列暂满", unavailable:"离线"};
      $("foreign-disclosure-status").textContent = [
        states[result.status], riskLabels[result.level], result.source,
        result.checked_at ? "核验时间 " + time(result.checked_at) : "",
        result.window_days ? "近 " + result.window_days + " 日" : "", result.notice, result.error,
      ].filter(Boolean).join(" · ");
      $("foreign-disclosures").innerHTML = result.events.length ? '<ul>' + result.events.map(row => {
        const link = row.source_url?.startsWith("https://") ? '<a rel="noopener noreferrer" target="_blank" href="'
          + esc(row.source_url) + '">' + esc(row.title) + '</a>' : esc(row.title);
        const announced = row.precision === "date" ? row.announced_at + "（仅有申报日期）"
          : quoteTime(row.announced_at);
        return '<li>' + link + '<small class="muted"> · ' + esc(announced) + ' · '
          + esc(riskLabels[row.level] || "一般披露") + '</small></li>';
      }).join("") + '</ul>' : "";
      if (result.status === "loading") disclosureTimer = setTimeout(loadDisclosures, 1000);
      refresh.disabled = result.status === "loading" || detailData?.active === false;
    } catch (error) {
      if (version !== disclosureVersion) return;
      $("foreign-disclosure-status").textContent = error.message;
      refresh.disabled = false;
    }
  }

  async function changeFavorite(symbol, operation, listingId) {
    mutationVersion++;
    data = await api(endpoint("favorite"),
      {symbol, action:operation, listing_id:listingId || ""}, "foreign-markets");
    mutationVersion++;
    render(page);
    if (page === "monitor") loadQuotes();
  }

  document.querySelector('.sidebar-bottom a').hidden = true;
  window.renderForeignMarket = render;
  $("open-security-search").onclick = () => openSearch();
  $("close-security-search").onclick = () => search.close();
  $("close-foreign-stock").onclick = () => detail.close();
  searchInput.oninput = () => {
    searchData = undefined;
    $("security-results").innerHTML = "";
    searchPager.hidden = true;
    searchResults();
  };
  searchPrevious.onclick = () => searchResults(0, Math.max(1, searchData.page - 1));
  searchNext.onclick = () => searchResults(0, searchData.page + 1);
  search.addEventListener("close", () => {
    searchVersion++;
    clearTimeout(searchTimer);
  });
  catalogRefresh.onclick = () => action(catalogRefresh, async () => {
    await api(endpoint("catalog-refresh"), {}, "foreign-markets");
    searchResults(0);
  }, "security-search-status");
  stockRefresh.onclick = () => loadStock(true);
  $("foreign-disclosure-refresh").onclick = () => loadDisclosures(true);
  detail.addEventListener("close", () => {
    detailVersion++;
    disclosureVersion++;
    clearTimeout(detailTimer);
    clearTimeout(disclosureTimer);
    disclosureTimer = null;
    delete $("foreign-disclosures").dataset.forListing;
    foreignChart?.dispose();
    foreignChart = null;
  });
  window.addEventListener("resize", () => foreignChart?.resize());
  favoriteButton.onclick = () => action(favoriteButton,
    () => changeFavorite(current.symbol, favoriteButton.dataset.foreignAction, current.listingId),
    "foreign-stock-note");
  document.addEventListener("click", event => {
    const button = event.target.closest(
      "[data-foreign-search], [data-foreign-symbol], [data-foreign-add], [data-foreign-remove], "
      + "[data-foreign-ledger-search], [data-ledger-symbol]"
    );
    if (!button) return;
    if (button.hasAttribute("data-foreign-search")) openSearch();
    else if (button.hasAttribute("data-foreign-ledger-search")) openSearch(true);
    else if (button.dataset.ledgerSymbol) {
      const row = searchData.rows.find(item => item.listing_id === button.dataset.listingId);
      const select = $("foreign-ledger")?.elements.symbol;
      if (!row || !select) return;
      const option = [...select.options].find(item => item.dataset.listingId === row.listing_id)
        || select.appendChild(new Option(row.symbol + " " + row.name, row.symbol));
      option.dataset.listingId = row.listing_id;
      select.selectedIndex = option.index;
      clearPreview();
      search.close();
    }
    else if (button.dataset.foreignSymbol) {
      openStock(button.dataset.foreignSymbol, button.dataset.listingId);
    }
    else if (button.dataset.foreignAdd) action(button,
      () => changeFavorite(button.dataset.foreignAdd, "add", button.dataset.listingId),
      "security-search-status");
    else action(button,
      () => changeFavorite(button.dataset.foreignRemove, "remove", button.dataset.listingId), "alert");
  });
  refreshButton.onclick = async () => {
    await action(refreshButton, async () => {
      await api(endpoint("refresh"), {}, "foreign-markets");
      await loadMarket();
    }, "alert");
    refreshButton.disabled = Boolean(data?.running);
  };
  route();
  loadMarket();
  setInterval(() => { if (!document.hidden) loadMarket(); }, 4000);
  setInterval(() => { if (!document.hidden && page === "monitor") loadQuotes(); }, 15000);
  setInterval(() => { if (!document.hidden && page === "models") loadValidation(); }, 30000);
})();
