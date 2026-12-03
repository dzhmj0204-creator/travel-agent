(() => {
  "use strict";

  const NODE_LABELS = {
    extract_request: "解析旅行需求",
    merge_request: "合并澄清补充",
    validate_request: "校验需求完整性",
    query_tools: "查询天气与景点",
    generate_itinerary: "生成行程",
    enrich_itinerary: "补齐地点信息",
    validate_itinerary: "预算与规则校验",
    finalize_plan: "保存行程版本",
    classify_intent: "判断这次意图",
    analyze_scope: "分析影响范围",
    apply_request_patch: "合并需求修改",
    prepare_budget_replan: "准备预算重算",
    replan_days: "重排指定日期",
    enrich_replan: "补齐重排地点",
    validate_replan: "重新校验预算",
    answer_question: "回答行程问题",
    suggest_new_trip: "建议新建行程",
    followup_clarification: "等待进一步说明"
  };

  const STATUS_LABELS = {
    queued: "排队中",
    running: "生成中",
    ready: "已就绪",
    planned: "已生成",
    degraded: "已生成 · 有提醒",
    needs_clarification: "待补充",
    failed: "失败",
    interrupted: "已中断"
  };

  const MISSING_LABELS = {
    city: "目的地",
    start_date: "出发日期",
    days: "旅行天数",
    budget_yuan: "预算"
  };

  const MEAL_LABELS = {
    breakfast: "早餐",
    lunch: "午餐",
    dinner: "晚餐",
    snack: "点心"
  };

  const TRANSPORT_LABELS = {
    walk: "步行",
    transit: "公共交通",
    drive: "驾车",
    other: "其他"
  };

  const state = {
    trip: null,
    recent: [],
    swiper: null,
    pageKeys: [],
    currentKey: "landing",
    busy: false,
    runId: null,
    source: null,
    eventsLog: [],
    tokens: 0,
    notice: null,
    lastError: null,
    pendingKind: "initial",
    dialogTarget: null,
    highlightKey: null,
    modelNote: "正在读取模型配置…",
    reducedMotion: window.matchMedia("(prefers-reduced-motion: reduce)").matches
  };

  const els = {
    slides: document.getElementById("slides"),
    title: document.getElementById("trip-title"),
    version: document.getElementById("version-badge"),
    mini: document.getElementById("mini-status"),
    toast: document.getElementById("toast"),
    dialog: document.getElementById("edit-dialog"),
    dialogTitle: document.getElementById("dialog-title"),
    dialogInput: document.getElementById("edit-input"),
    quickChips: document.getElementById("quick-chips")
  };

  let toastTimer = null;

  init();

  function init() {
    renderAll("landing");
    initSwiper();
    bindGlobalEvents();
    loadRecent();
    loadHealth();
    handleRoute();
  }

  function initSwiper() {
    if (!window.Swiper) {
      toast("翻页组件未加载，页面仍可阅读。", true);
      return;
    }
    state.swiper = new Swiper("#swiper", {
      direction: "vertical",
      speed: state.reducedMotion ? 0 : 520,
      mousewheel: {
        forceToAxis: true,
        releaseOnEdges: true,
        sensitivity: 0.9
      },
      keyboard: { enabled: true, onlyInViewport: true },
      pagination: {
        el: ".swiper-pagination",
        clickable: true
      },
      a11y: { enabled: true },
      grabCursor: true,
      resistanceRatio: 0.72,
      touchReleaseOnEdges: true,
      watchOverflow: true,
      observer: true,
      observeParents: true
    });
    state.swiper.on("slideChange", () => {
      const key = state.pageKeys[state.swiper.activeIndex];
      if (!key) return;
      state.currentKey = key;
      replaceHash(key);
      updateIdleMini();
    });
  }

  function bindGlobalEvents() {
    document.addEventListener("click", (event) => {
      const target = event.target.closest("[data-action]");
      if (!target) return;
      const action = target.dataset.action;
      if (action === "new-trip") {
        event.preventDefault();
        newTrip();
      } else if (action === "load-trip") {
        event.preventDefault();
        loadTrip(target.dataset.tripId, "cover");
      } else if (action === "go-day") {
        event.preventDefault();
        setPage(`day-${Number(target.dataset.dayIndex)}`);
      } else if (action === "edit-day") {
        event.preventDefault();
        openEditDialog("day", Number(target.dataset.dayIndex));
      } else if (action === "edit-budget") {
        event.preventDefault();
        openEditDialog("budget");
      } else if (action === "quick-chip") {
        event.preventDefault();
        els.dialogInput.value = target.dataset.text || "";
        els.dialogInput.focus();
      } else if (action === "retry") {
        event.preventDefault();
        retryRun();
      } else if (action === "close-dialog" || action === "cancel-dialog") {
        event.preventDefault();
        closeDialog();
      } else if (action === "back-cover") {
        event.preventDefault();
        setPage("cover");
      } else if (action === "open-budget") {
        event.preventDefault();
        setPage("budget");
      } else if (action === "open-running") {
        event.preventDefault();
        setPage("running");
      } else if (action === "set-page") {
        event.preventDefault();
        setPage(target.dataset.page);
      }
    });

    document.addEventListener("submit", (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      if (form.id === "compose-form") {
        event.preventDefault();
        submitCompose(form);
      } else if (form.id === "clarify-form") {
        event.preventDefault();
        submitClarify(form);
      } else if (form.id === "edit-form") {
        event.preventDefault();
        submitEdit(form);
      }
    });

    document.getElementById("edit-dialog").addEventListener("click", (event) => {
      if (event.target === els.dialog) closeDialog();
    });
    document.getElementById("new-trip-button").addEventListener("click", newTrip);
    document.getElementById("logout-button")?.addEventListener("click", logout);
    window.addEventListener("hashchange", handleRoute);
  }

  function renderAll(targetKey) {
    const slides = [];
    const keys = [];

    if (!state.trip) {
      slides.push(renderLanding());
      keys.push("landing");
    } else {
      slides.push(renderCover());
      keys.push("cover");

      if (state.busy && !state.trip.plan) {
        slides.push(renderRunning());
        keys.push("running");
      }
      if (state.trip.status === "needs_clarification") {
        slides.push(renderClarify());
        keys.push("clarify");
      }
      if (state.trip.plan && Array.isArray(state.trip.plan.days)) {
        state.trip.plan.days.forEach((day, index) => {
          slides.push(renderDay(day, index));
          keys.push(`day-${index}`);
        });
        slides.push(renderBudget());
        keys.push("budget");
      }
      if (state.notice) {
        slides.push(renderNotice());
        keys.push("notice");
      }
      if (state.lastError && !state.trip.plan && !state.busy) {
        slides.push(renderError());
        keys.push("error");
      }
    }

    state.pageKeys = keys;
    if (state.swiper) {
      state.swiper.removeAllSlides();
    }
    els.slides.innerHTML = slides.join("");
    updateTopbar();
    renderTimeline();
    updateModelNote();

    if (state.swiper) {
      state.swiper.update();
      state.swiper.updateSlides();
      state.swiper.updateProgress();
      const desired = targetKey || state.currentKey || "cover";
      let index = keys.indexOf(desired);
      if (index < 0) index = 0;
      state.swiper.slideTo(index, 0);
      state.currentKey = keys[index];
      replaceHash(state.currentKey);
    }

    if (state.highlightKey) {
      const key = state.highlightKey;
      state.highlightKey = null;
      window.requestAnimationFrame(() => {
        const section = document.querySelector(
          `.swiper-slide[data-page="${cssEscape(key)}"]`
        );
        if (section) {
          section.classList.add("highlight");
          window.setTimeout(() => section.classList.remove("highlight"), 1900);
        }
      });
    }
    window.requestAnimationFrame(() => state.swiper && state.swiper.update());
  }

  function renderLanding() {
    return slide("landing", `
      <div class="slide-inner">
        <div class="landing">
          <div class="landing-copy">
            <p class="eyebrow">A SLOW TRAVEL NOTEBOOK</p>
            <h1 class="hero-title">把想去的地方，<br />过成<em>几天</em>。</h1>
            <p class="hero-copy">
              说出目的地、日期、预算和偏好。行页会先查天气与景点，
              再排成一份能按天翻阅、能单独修改的旅行手账。
            </p>
            <div class="hero-notes">
              <span>真实天气</span>
              <span>景点证据</span>
              <span>预算校验</span>
              <span>按天重排</span>
            </div>
          </div>
          <div class="landing-visual">
            <figure class="landing-photo">
              <img src="/static/assets/lake.jpg" alt="湖面、归舟与远山" />
              <figcaption>
                <span>湖蓝归舟</span>
                <small>让出发的心情，先抵达一片有水的风景。</small>
              </figcaption>
            </figure>
            <form id="compose-form" class="compose-card">
              <span class="compose-stamp">行页<br />TRIP</span>
              <label class="field-label" for="compose-input">一句话说出你的旅行</label>
              <textarea id="compose-input" name="text" maxlength="2000" required
                placeholder="例如：2026年12月2日去杭州三天，预算2000元，喜欢自然风景，不想安排太紧凑。"></textarea>
              <div class="compose-actions">
                <span class="compose-hint">信息不全也没关系，系统会先追问。</span>
                <button id="compose-submit" class="primary-button" type="submit">生成行程</button>
              </div>
              <p id="model-note" class="compose-hint">正在读取模型配置…</p>
            </form>
            <div id="recent-section" class="recent">
              ${renderRecentList()}
            </div>
          </div>
        </div>
      </div>
    `);
  }

  async function loadHealth() {
    try {
      const health = await api("/health");
      const label = (health?.llm_label || "").replace(":", " · ");
      state.modelNote = label
        ? `模型 ${label}；完整规划通常需要 20–60 秒。`
        : "完整规划通常需要 20–60 秒。";
    } catch {
      state.modelNote = "模型状态暂不可用；仍可继续生成行程。";
    }
    updateModelNote();
  }

  function updateModelNote() {
    const node = document.getElementById("model-note");
    if (node) node.textContent = state.modelNote;
  }

  function renderRecentList() {
    if (!state.recent.length) {
      return `
        <div class="recent-head">
          <h2>最近行程</h2>
          <span class="status-tag">还没有记录</span>
        </div>
      `;
    }
    return `
      <div class="recent-head">
        <h2>最近行程</h2>
        <span class="status-tag">${state.recent.length} 条</span>
      </div>
      <div class="recent-list">
        ${state.recent.map((item) => `
          <button class="recent-item" data-action="load-trip" data-trip-id="${esc(item.trip_id)}">
            <span>
              <strong>${esc(item.title)}</strong>
              <small>${esc(formatDateTime(item.updated_at))} · v${esc(item.plan_version || 0)}</small>
            </span>
            <span class="status-tag ${item.status === "running" ? "is-live" : ""}">
              ${esc(STATUS_LABELS[item.status] || item.status)}
            </span>
          </button>
        `).join("")}
      </div>
    `;
  }

  function renderCover() {
    const trip = state.trip;
    const plan = trip.plan;
    const request = trip.request || {};
    const title = plan?.city || request.city || trip.title || "未命名行程";
    const days = plan?.days?.length || request.days || 0;
    const budget = plan?.budget;
    const status = STATUS_LABELS[trip.status] || trip.status || "准备中";
    const actions = [];

    if (plan) {
      actions.push(`<button class="primary-button" type="button" data-action="go-day" data-day-index="0">开始阅读第 1 天</button>`);
      actions.push(`<button class="ghost-button" type="button" data-action="open-budget">查看预算</button>`);
      actions.push(`<button class="ghost-button" type="button" data-action="edit-budget">调整预算</button>`);
    } else if (trip.status === "needs_clarification") {
      actions.push(`<button class="primary-button" type="button" data-action="set-page" data-page="clarify">继续补充信息</button>`);
    } else if (state.busy) {
      actions.push(`<button class="primary-button" type="button" data-action="open-running">查看生成进度</button>`);
    } else if (trip.resumable) {
      actions.push(`<button class="primary-button" type="button" data-action="retry">恢复上次运行</button>`);
    }
    if (trip.resumable && plan) {
      actions.push(`<button class="ghost-button" type="button" data-action="retry">恢复中断的运行</button>`);
    }

    return slide("cover", `
      <div class="slide-inner">
        <div class="cover-grid">
          <div class="cover-copy">
            <p class="eyebrow">ITINERARY / ${esc(status)}</p>
            <h1 class="cover-city">${esc(title)}</h1>
            <p class="cover-sub">
              ${plan ? `${esc(formatDate(plan.start_date))} 出发 · ${days} 天 · 计划版本 v${esc(plan.plan_version)}` : esc(trip.clarification || "正在把你的需求整理成可执行的行程。")}
            </p>
            <div class="cover-meta">
              <div class="meta-card">
                <small>DAYS</small>
                <strong>${days ? `${days} 天` : "待定"}</strong>
              </div>
              <div class="meta-card">
                <small>BUDGET</small>
                <strong>${budget ? `¥${money(budget.budget_limit_yuan)}` : request.budget_yuan ? `¥${money(request.budget_yuan)}` : "待定"}</strong>
              </div>
              <div class="meta-card">
                <small>SPENT</small>
                <strong>${budget ? `¥${money(budget.total_yuan)}` : "待核算"}</strong>
              </div>
            </div>
            <div class="cover-actions">${actions.join("")}</div>
          </div>
          <div class="cover-visual">
            <img src="/static/assets/lake.jpg" alt="湖面、归舟与远山" />
            <div class="cover-photo-caption">
              <span>${esc(title)} · ${days ? `${days} 天` : "等待出发"}</span>
              <small>TRAVEL NOTES / ${esc(String(trip.plan_version || 0).padStart(2, "0"))}</small>
            </div>
            <div class="cover-stamp">TRAVEL<br />NOTES<br />${esc(String(trip.plan_version || 0).padStart(2, "0"))}</div>
          </div>
        </div>
      </div>
    `);
  }

  function renderRunning() {
    const replan = state.pendingKind === "replan";
    return slide("running", `
      <div class="slide-inner">
        <div class="running-layout">
          <div>
            <p class="eyebrow">LIVE RUN / ${replan ? "REPLAN" : "PLAN"}</p>
            <h1 class="running-title">${replan ? "正在只改<br />你指定的那几天。" : "正在把愿望<br />排成可执行的几天。"}</h1>
            <p class="running-copy">
              ${replan
                ? "未受影响的日期会逐字段保留；重排完成后预算会重新核算，版本号递增。"
                : "系统会先查询真实天气与景点，再生成结构化行程，最后做预算与规则校验。下面是真实节点进度。"}
            </p>
            <div class="token-meter">
              <strong id="token-count">${state.tokens}</strong>
              <span>字符已生成</span>
            </div>
            <div class="skeleton" aria-hidden="true"><span></span><span></span><span></span></div>
          </div>
          <div>
            <ul id="timeline" class="timeline">
              <li class="timeline-item">正在连接运行事件…</li>
            </ul>
          </div>
        </div>
      </div>
    `);
  }

  function renderClarify() {
    const trip = state.trip;
    const missing = (trip.missing_fields || []).map(
      (field) => `<li>${esc(MISSING_LABELS[field] || field)}</li>`
    ).join("");
    const message = trip.clarification
      || lastAssistantMessage("clarification")
      || "还需要补充一些信息，我才能开始规划。";
    return slide("clarify", `
      <div class="slide-inner">
        <div class="clarify-card">
          <p class="eyebrow">MISSING DETAILS</p>
          <blockquote class="quote">${esc(message)}</blockquote>
          ${missing ? `<ul class="missing-list">${missing}</ul>` : ""}
          <form id="clarify-form" class="clarify-form">
            <label class="field-label" for="clarify-input">补充信息</label>
            <textarea id="clarify-input" class="compose-card-textarea" name="text" rows="4" maxlength="2000" required
              placeholder="例如：2026年12月2日出发，预算3000元。"></textarea>
            <div class="compose-actions">
              <span class="compose-hint">只补充缺失字段即可，已有信息会保留。</span>
              <button class="primary-button" type="submit">继续生成</button>
            </div>
          </form>
        </div>
      </div>
    `);
  }

  function renderDay(day, index) {
    const city = state.trip.plan?.city || state.trip.request?.city || "";
    const weather = weatherFor(day.date);
    const total = dayCost(day);
    const attractions = (day.attractions || []).map((item, itemIndex) => `
      <article class="attraction-card">
        <span class="attraction-index">${String(itemIndex + 1).padStart(2, "0")}</span>
        <div>
          <h3 class="attraction-name">${esc(item.name)}</h3>
          <p class="attraction-meta">
            ${esc(item.category || "景点")} · 建议 ${esc(item.visit_minutes || 0)} 分钟
            ${item.address ? ` · ${esc(item.address)}` : ""}
          </p>
          ${item.notes ? `<p class="attraction-meta">${esc(item.notes)}</p>` : ""}
        </div>
        <div class="attraction-side">
          <div>${item.ticket_yuan ? `门票 ¥${money(item.ticket_yuan)}` : "免门票"}</div>
        </div>
      </article>
    `).join("");

    const meals = (day.meals || []).map((meal) => `
      <div class="info-row">
        <span>${esc(MEAL_LABELS[meal.slot] || meal.slot)} · ${esc(meal.name)}</span>
        <span>¥${money(meal.estimated_yuan)}</span>
      </div>
    `).join("") || `<p class="empty-note">没有安排餐食。</p>`;

    const transport = (day.transport || []).map((leg) => `
      <div class="info-row">
        <span>${esc(TRANSPORT_LABELS[leg.mode] || leg.mode)} · ${esc(leg.from_name)} → ${esc(leg.to_name)}</span>
        <span>${esc(leg.minutes)} 分钟 · ¥${money(leg.estimated_yuan)}</span>
      </div>
    `).join("") || `<p class="empty-note">没有点对点交通。</p>`;

    const previous = index > 0
      ? `<button type="button" data-action="go-day" data-day-index="${index - 1}" aria-label="上一天">←</button>`
      : "";
    const next = index < (state.trip.plan?.days?.length || 0) - 1
      ? `<button type="button" data-action="go-day" data-day-index="${index + 1}" aria-label="下一天">→</button>`
      : "";

    return slide(`day-${index}`, `
      <div class="slide-inner">
        <div class="day-layout">
          <aside class="day-rail">
            <div class="day-number">
              <small>DAY</small><br />${String(index + 1).padStart(2, "0")}
            </div>
            <div class="day-date">
              ${esc(formatDate(day.date))}<br />${esc(city)}
            </div>
            ${weather ? `<span class="weather-chip">${esc(weather.condition)} · ${esc(weather.temp_low_c)}–${esc(weather.temp_high_c)}℃</span>` : ""}
          </aside>
          <div class="day-main">
            <div class="day-visual" aria-hidden="true">
              <img src="${index % 2 === 0 ? "/static/assets/lake.jpg" : "/static/assets/temple.jpg"}" alt="" loading="lazy" />
              <span>${esc(city)} · DAY ${String(index + 1).padStart(2, "0")}</span>
            </div>
            <div class="day-head">
              <div>
                <p class="eyebrow">DAY ${String(index + 1).padStart(2, "0")} / ${String(state.trip.plan?.days?.length || 0).padStart(2, "0")}</p>
                <h2 class="day-summary">${esc(day.summary || "这一天，慢慢走。")}</h2>
              </div>
              <div class="day-total">当日小计<strong>¥${money(total)}</strong></div>
            </div>
            <div class="attraction-list">
              ${attractions || `<p class="empty-note">这一天没有景点安排。</p>`}
            </div>
            <div class="day-columns">
              <div class="info-card">
                <h3>MEALS / 餐食</h3>
                ${meals}
              </div>
              <div class="info-card">
                <h3>STAY / 住宿</h3>
                ${day.hotel ? `
                  <div class="info-row"><span>${esc(day.hotel.name)}</span><span>¥${money(day.hotel.estimated_yuan_per_night)} / 晚</span></div>
                ` : `<p class="empty-note">当晚没有住宿安排。</p>`}
                <h3 style="margin-top:16px">MOVE / 交通</h3>
                ${transport}
              </div>
            </div>
            ${day.notes?.length ? `<ul class="day-notes">${day.notes.map((note) => `<li>${esc(note)}</li>`).join("")}</ul>` : ""}
            <div class="day-footer">
              <button class="text-button" type="button" data-action="edit-day" data-day-index="${index}">改这一天</button>
              <div class="slide-nav">${previous}${next}</div>
            </div>
          </div>
        </div>
      </div>
    `);
  }

  function renderBudget() {
    const plan = state.trip.plan;
    const budget = plan.budget;
    const days = plan.days || [];
    const total = budget.total_yuan || 1;
    const rows = [
      ["门票", budget.attractions_yuan, "var(--coral)"],
      ["餐饮", budget.meals_yuan, "var(--gold)"],
      ["住宿", budget.hotels_yuan, "var(--lake)"],
      ["交通", budget.transport_yuan, "var(--leaf)"]
    ];
    const versions = state.trip.plans || [];
    const warnings = state.trip.warnings || [];
    return slide("budget", `
      <div class="slide-inner">
        <div class="budget-layout">
          <div>
            <p class="eyebrow">BUDGET / v${esc(plan.plan_version)}</p>
            <h1 class="cover-city">${esc(plan.city)}</h1>
            <p class="cover-sub">
              ${days.length} 天行程的预算回执。${budget.within_budget ? "目前仍在预算内。" : `目前超出预算 ¥${money(budget.over_by_yuan)}。`}
            </p>
            <div class="cover-actions">
              <button class="primary-button" type="button" data-action="go-day" data-day-index="0">回到第一天</button>
              <button class="ghost-button" type="button" data-action="edit-budget">调整预算</button>
              <button class="ghost-button" type="button" data-action="back-cover">回到封面</button>
            </div>
            <div class="versions">
              <p class="field-label">版本记录</p>
              <div class="version-list">
                ${versions.length ? versions.slice().reverse().map((item) => `
                  <div class="version-row">
                    <strong>v${esc(item.version)}</strong>
                    <span>${esc(STATUS_LABELS[item.status] || item.status)} · ${esc(item.changed_days?.length ? `更新 ${item.changed_days.map((day) => `第${day + 1}天`).join("、")}` : "预算/局部调整")}</span>
                    <span>${esc(formatDateTime(item.created_at))}</span>
                  </div>
                `).join("") : `<p class="empty-note">还没有版本记录。</p>`}
              </div>
            </div>
          </div>
          <div>
            <div class="receipt">
              <div class="receipt-head">
                <span>行页 · 预算回执</span>
                <span>${esc(formatDate(plan.start_date))}</span>
              </div>
              <p class="receipt-total"><small>¥</small>${money(budget.total_yuan)}</p>
              <p class="receipt-sub">
                预算 ¥${money(budget.budget_limit_yuan)} ·
                ${budget.within_budget ? `剩余 ¥${money(budget.budget_limit_yuan - budget.total_yuan)}` : `超支 ¥${money(budget.over_by_yuan)}`}
              </p>
              <div class="budget-bars">
                ${rows.map(([label, value, color]) => `
                  <div class="budget-row">
                    <span>${label}</span>
                    <div class="bar-track"><div class="bar-fill" style="--w:${Math.min(100, Math.round((value / total) * 100))}%;--c:${color}"></div></div>
                    <span>¥${money(value)}</span>
                  </div>
                `).join("")}
              </div>
              ${warnings.length ? `<ul class="warnings">${warnings.map((warning) => `<li>${esc(warning)}</li>`).join("")}</ul>` : ""}
            </div>
          </div>
        </div>
      </div>
    `);
  }

  function renderNotice() {
    const notice = state.notice || { title: "关于这次行程", message: "" };
    return slide("notice", `
      <div class="slide-inner">
        <div class="notice-card">
          <p class="eyebrow">NOTE FROM THE ROAD</p>
          <h1>${esc(notice.title)}</h1>
          <p class="notice-body">${esc(notice.message)}</p>
          <div class="notice-actions">
            ${state.trip?.plan ? `<button class="primary-button" type="button" data-action="back-cover">返回行程</button>` : ""}
            <button class="ghost-button" type="button" data-action="new-trip">新建行程</button>
          </div>
        </div>
      </div>
    `);
  }

  function renderError() {
    return slide("error", `
      <div class="slide-inner">
        <div class="notice-card">
          <p class="eyebrow">RUN INTERRUPTED</p>
          <h1>这次没有成功完成。</h1>
          <p class="notice-body">${esc(state.lastError || "模型或运行环境暂时不可用。")}</p>
          <div class="notice-actions">
            <button class="primary-button" type="button" data-action="retry">重试</button>
            <button class="ghost-button" type="button" data-action="new-trip">新建行程</button>
          </div>
        </div>
      </div>
    `);
  }

  function slide(key, inner) {
    return `<section class="swiper-slide" data-page="${esc(key)}" aria-label="${esc(key)}">${inner}</section>`;
  }

  function updateTopbar() {
    const trip = state.trip;
    els.title.textContent = trip?.title || "智能旅行助手";
    if (trip?.plan_version) {
      els.version.hidden = false;
      els.version.textContent = `v${trip.plan_version}`;
    } else {
      els.version.hidden = true;
    }
    els.mini.classList.toggle("is-busy", state.busy);
    updateIdleMini();
  }

  function updateIdleMini() {
    if (state.busy) return;
    const text = els.mini.querySelector(".mini-status-text");
    if (!text) return;
    if (!state.trip) {
      text.textContent = "准备出发";
      return;
    }
    if (state.currentKey.startsWith("day-")) {
      const index = Number(state.currentKey.split("-")[1]);
      const total = state.trip.plan?.days?.length || 0;
      text.textContent = `第 ${index + 1} 天 / 共 ${total} 天`;
    } else if (state.currentKey === "budget") {
      text.textContent = "预算总结";
    } else if (state.currentKey === "clarify") {
      text.textContent = "等待补充信息";
    } else {
      text.textContent = STATUS_LABELS[state.trip.status] || "已就绪";
    }
  }

  function setMini(text, busy) {
    els.mini.classList.toggle("is-busy", Boolean(busy));
    const label = els.mini.querySelector(".mini-status-text");
    if (label) label.textContent = text;
  }

  function renderTimeline() {
    const timeline = document.getElementById("timeline");
    if (!timeline) return;
    if (!state.eventsLog.length) {
      timeline.innerHTML = `<li class="timeline-item">正在等待第一个节点…</li>`;
      return;
    }
    timeline.innerHTML = state.eventsLog.map((item) => {
      const statusClass = item.status === "active"
        ? "is-active"
        : item.status === "error"
          ? "is-error"
          : "is-done";
      const detail = item.status === "active"
        ? "运行中"
        : item.status === "error"
          ? "失败"
          : item.duration_ms != null
            ? `${item.duration_ms} ms`
            : "完成";
      return `
        <li class="timeline-item ${statusClass}">
          <span>${esc(NODE_LABELS[item.node] || item.node)}</span>
          <small>${esc(detail)}</small>
        </li>
      `;
    }).join("");
  }

  function onNodeStart(node) {
    state.eventsLog.push({ node, status: "active", duration_ms: null });
    renderTimeline();
    setMini(`${NODE_LABELS[node] || node}…`, true);
    updateFloating();
  }

  function onNodeEnd(node, status, durationMs) {
    for (let index = state.eventsLog.length - 1; index >= 0; index -= 1) {
      const item = state.eventsLog[index];
      if (item.node === node && item.status === "active") {
        item.status = status === "error" ? "error" : "done";
        item.duration_ms = durationMs;
        break;
      }
    }
    renderTimeline();
    updateFloating();
  }

  function showFloatingProgress() {
    let node = document.getElementById("floating-progress");
    if (!node) {
      node = document.createElement("div");
      node.id = "floating-progress";
      node.className = "floating-progress";
      node.innerHTML = `<span class="spinner" aria-hidden="true"></span><span id="floating-text">正在重排…</span>`;
      document.body.appendChild(node);
    }
    node.classList.add("is-visible");
    updateFloating();
  }

  function hideFloatingProgress() {
    const node = document.getElementById("floating-progress");
    if (node) node.classList.remove("is-visible");
  }

  function updateFloating() {
    const label = document.getElementById("floating-text");
    if (!label) return;
    const active = [...state.eventsLog].reverse().find((item) => item.status === "active");
    label.textContent = active ? `${NODE_LABELS[active.node] || active.node}…` : "正在重排…";
  }

  function openEvents(runId) {
    closeEvents();
    state.runId = runId;
    state.busy = true;
    state.eventsLog = [];
    state.tokens = 0;
    updateTopbar();
    setMini("已连接，等待节点…", true);

    const source = new EventSource(
      `/trips/${encodeURIComponent(state.trip.trip_id)}/events?run_id=${encodeURIComponent(runId)}`
    );
    state.source = source;

    source.addEventListener("open", () => {
      setMini("已连接，等待节点…", true);
    });
    source.addEventListener("node_start", (event) => {
      const data = parseEvent(event);
      if (data?.node) onNodeStart(data.node);
    });
    source.addEventListener("node_end", (event) => {
      const data = parseEvent(event);
      if (data?.node) onNodeEnd(data.node, data.status, data.duration_ms);
    });
    source.addEventListener("token", (event) => {
      const data = parseEvent(event);
      if (!data) return;
      state.tokens += Number(data.chars || 0);
      const token = document.getElementById("token-count");
      if (token) token.textContent = String(state.tokens);
    });
    source.addEventListener("error", (event) => {
      const data = parseEvent(event);
      if (data?.message) {
        toast(data.message, true);
        state.lastError = data.message;
      }
    });
    source.addEventListener("done", (event) => {
      const data = parseEvent(event);
      if (data) handleDone(data);
    });
    source.onerror = () => {
      if (state.source && state.source.readyState === EventSource.CLOSED) {
        setMini("事件流已断开", false);
      } else {
        setMini("连接中断，自动重连…", true);
      }
    };
  }

  function closeEvents() {
    if (state.source) {
      state.source.close();
      state.source = null;
    }
  }

  async function handleDone(data) {
    const kind = state.pendingKind;
    closeEvents();
    state.busy = false;
    state.runId = null;
    hideFloatingProgress();
    const previousVersion = state.trip?.plan_version || 0;
    try {
      await refreshSnapshot();
    } catch (error) {
      toast(error.message || "刷新行程失败", true);
    }

    const outcome = data.outcome || data.plan_status;
    state.lastError = outcome === "failed"
      ? (data.errors?.[data.errors.length - 1] || "运行失败")
      : null;

    if (outcome === "needs_clarification") {
      state.notice = null;
      renderAll("clarify");
      toast("还需要补充信息，已经保留上次填写的内容。");
      return;
    }
    if (outcome === "planned" || outcome === "degraded") {
      const changed = Array.isArray(data.changed_days) ? data.changed_days : [];
      let target = "day-0";
      if (kind === "replan") {
        if (changed.length > 0) target = `day-${changed[0]}`;
        else target = "budget";
      }
      state.highlightKey = target;
      state.notice = null;
      renderAll(target);
      const version = Number(data.plan_version || state.trip?.plan_version || 0);
      if (kind === "replan") {
        if (changed.length === 1) toast(`仅更新第 ${changed[0] + 1} 天 · v${version}`);
        else if (changed.length > 1) toast(`本次更新 ${changed.length} 天 · v${version}`);
        else toast(`预算与校验已更新 · v${version}`);
      } else {
        toast(`行程已生成 · v${version}${outcome === "degraded" ? "，有提醒" : ""}`);
      }
      loadRecent();
      return;
    }
    if (outcome === "answered" || outcome === "new_trip_suggested") {
      state.notice = {
        title: outcome === "new_trip_suggested" ? "这是一个新行程" : "关于你的问题",
        message: data.assistant_message || "当前没有更多信息。"
      };
      renderAll("notice");
      return;
    }
    if (outcome === "failed") {
      const hasPlan = Boolean(state.trip?.plan);
      if (hasPlan) {
        const target = state.pageKeys.includes(state.currentKey) ? state.currentKey : "cover";
        renderAll(target);
        toast(`修改失败，已保留上一版：${state.lastError}`, true);
      } else {
        renderAll("error");
      }
      return;
    }
    renderAll("cover");
  }

  async function submitCompose(form) {
    const input = form.querySelector("textarea");
    const button = form.querySelector("button[type=submit]");
    const text = input.value.trim();
    if (!text) {
      toast("先写一句旅行需求。", true);
      input.focus();
      return;
    }
    button.disabled = true;
    try {
      const data = await api("/trips", {
        method: "POST",
        body: JSON.stringify({ text })
      });
      state.trip = {
        trip_id: data.trip_id,
        title: "正在生成",
        status: "running",
        plan: null,
        plan_version: 0,
        messages: [],
        plans: []
      };
      state.pendingKind = "initial";
      state.notice = null;
      state.lastError = null;
      state.currentKey = "running";
      renderAll("running");
      openEvents(data.run_id);
    } catch (error) {
      toast(error.message || "创建行程失败", true);
    } finally {
      button.disabled = false;
    }
  }

  async function submitClarify(form) {
    const input = form.querySelector("textarea");
    const button = form.querySelector("button[type=submit]");
    const text = input.value.trim();
    if (!text) {
      toast("补充一点信息再继续。", true);
      return;
    }
    button.disabled = true;
    try {
      const data = await api(`/trips/${state.trip.trip_id}/messages`, {
        method: "POST",
        body: JSON.stringify({ text })
      });
      state.pendingKind = "clarify";
      state.currentKey = "running";
      renderAll("running");
      openEvents(data.run_id);
    } catch (error) {
      toast(error.message || "提交失败", true);
    } finally {
      button.disabled = false;
    }
  }

  async function submitEdit(form) {
    const text = els.dialogInput.value.trim();
    if (!text) {
      toast("写一句修改要求。", true);
      return;
    }
    closeDialog();
    try {
      const data = await api(`/trips/${state.trip.trip_id}/messages`, {
        method: "POST",
        body: JSON.stringify({ text })
      });
      state.pendingKind = "replan";
      showFloatingProgress();
      setMini("正在重排，请稍候…", true);
      openEvents(data.run_id);
    } catch (error) {
      toast(error.message || "修改失败", true);
    }
  }

  function openEditDialog(kind, dayIndex) {
    state.dialogTarget = { kind, dayIndex };
    if (kind === "budget") {
      els.dialogTitle.textContent = "调整预算";
      els.dialogInput.placeholder = "例如：把预算改成 3000 元，并尽量控制在预算内。";
      els.dialogInput.value = "";
      els.quickChips.innerHTML = [
        "预算改成 3000 元",
        "预算改成 2500 元",
        "尽量控制在预算内"
      ].map((text) => `<button type="button" data-action="quick-chip" data-text="${esc(text)}">${esc(text)}</button>`).join("");
    } else {
      const day = state.trip?.plan?.days?.[dayIndex];
      els.dialogTitle.textContent = `改第 ${dayIndex + 1} 天`;
      els.dialogInput.placeholder = "例如：轻松一点，少走路，多留时间喝茶。";
      els.dialogInput.value = "";
      els.quickChips.innerHTML = [
        "轻松一点，少走路",
        "换成美食主题",
        "加一个博物馆",
        "下午留白，早点回酒店"
      ].map((text) => `<button type="button" data-action="quick-chip" data-text="${esc(text)}">${esc(text)}</button>`).join("");
      if (day) {
        els.dialogInput.placeholder = `当前第 ${dayIndex + 1} 天：${day.summary || "未命名"}。想怎么改？`;
      }
    }
    if (typeof els.dialog.showModal === "function") els.dialog.showModal();
    window.setTimeout(() => els.dialogInput.focus(), 30);
  }

  function closeDialog() {
    if (els.dialog.open) els.dialog.close();
    state.dialogTarget = null;
  }

  async function retryRun() {
    if (!state.trip) return;
    try {
      let data;
      if (state.trip.resumable_run_id) {
        data = await api(`/trips/${state.trip.trip_id}/resume`, { method: "POST" });
      } else {
        const lastUser = [...(state.trip.messages || [])].reverse().find((message) => message.role === "user");
        if (!lastUser) {
          toast("没有可重试的用户消息。", true);
          return;
        }
        data = await api(`/trips/${state.trip.trip_id}/messages`, {
          method: "POST",
          body: JSON.stringify({ text: lastUser.content })
        });
      }
      state.pendingKind = "initial";
      state.currentKey = "running";
      renderAll("running");
      openEvents(data.run_id);
    } catch (error) {
      toast(error.message || "重试失败", true);
    }
  }

  async function refreshSnapshot() {
    const snapshot = await api(`/trips/${state.trip.trip_id}`);
    state.trip = snapshot;
    state.lastError = null;
    updateTopbar();
    return snapshot;
  }

  async function loadTrip(tripId, targetKey) {
    try {
      const snapshot = await api(`/trips/${tripId}`);
      state.trip = snapshot;
      state.notice = null;
      state.lastError = null;
      const hasPlan = Boolean(snapshot.plan);
      const active = snapshot.active_run_id;
      let key = targetKey || "cover";
      if (snapshot.status === "needs_clarification") key = "clarify";
      else if (!hasPlan && snapshot.status === "failed") key = "error";
      else if (!hasPlan && active) key = "running";
      else if (!hasPlan && snapshot.resumable) key = "cover";
      renderAll(key);
      if (active) {
        state.pendingKind = hasPlan ? "replan" : "initial";
        if (hasPlan) showFloatingProgress();
        openEvents(active);
      }
    } catch (error) {
      toast(error.message || "读取行程失败", true);
      state.trip = null;
      renderAll("landing");
      loadRecent();
    }
  }

  async function loadRecent() {
    try {
      state.recent = await api("/trips?limit=6");
      const section = document.getElementById("recent-section");
      if (section) section.innerHTML = renderRecentList();
    } catch {
      state.recent = [];
    }
  }

  function newTrip() {
    closeEvents();
    hideFloatingProgress();
    state.trip = null;
    state.busy = false;
    state.runId = null;
    state.eventsLog = [];
    state.tokens = 0;
    state.notice = null;
    state.lastError = null;
    state.pendingKind = "initial";
    state.currentKey = "landing";
    renderAll("landing");
    replaceHash("landing");
    loadRecent();
    window.setTimeout(() => {
      const input = document.getElementById("compose-input");
      if (input) input.focus();
    }, 80);
  }

  function handleRoute() {
    const route = parseHash();
    if (!route.tripId) {
      if (state.trip) {
        state.trip = null;
        state.busy = false;
        closeEvents();
        renderAll("landing");
      }
      loadRecent();
      return;
    }
    if (!state.trip || state.trip.trip_id !== route.tripId) {
      loadTrip(route.tripId, route.key);
      return;
    }
    if (route.key && state.pageKeys.includes(route.key)) {
      setPage(route.key);
    }
  }

  function setPage(key, speed) {
    if (!state.swiper) return;
    const index = state.pageKeys.indexOf(key);
    if (index < 0) return;
    state.currentKey = key;
    state.swiper.slideTo(index, speed ?? (state.reducedMotion ? 0 : 480));
    replaceHash(key);
    updateIdleMini();
  }

  function parseHash() {
    const raw = window.location.hash.replace(/^#\/?/, "");
    if (!raw) return { tripId: null, key: "landing" };
    const parts = raw.split("/").filter(Boolean);
    if (parts[0] !== "trip" || !parts[1]) {
      return { tripId: null, key: "landing" };
    }
    const tripId = decodeURIComponent(parts[1]);
    if (!parts[2]) return { tripId, key: "cover" };
    if (parts[2] === "day") {
      const day = Number(parts[3] || "1");
      return { tripId, key: `day-${Math.max(0, day - 1)}` };
    }
    return { tripId, key: parts[2] };
  }

  function replaceHash(key) {
    const next = hashFor(key);
    if (window.location.hash !== next) {
      window.history.replaceState(null, "", next);
    }
  }

  function hashFor(key) {
    if (key === "landing" || !state.trip) return "#/";
    const id = encodeURIComponent(state.trip.trip_id);
    if (key === "cover") return `#/trip/${id}`;
    if (key.startsWith("day-")) {
      return `#/trip/${id}/day/${Number(key.split("-")[1]) + 1}`;
    }
    return `#/trip/${id}/${key}`;
  }

  function parseEvent(event) {
    if (!event || !event.data) return null;
    try {
      return JSON.parse(event.data);
    } catch {
      return null;
    }
  }

  async function api(path, options = {}) {
    const response = await fetch(path, {
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
      ...options
    });
    let payload = null;
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
    if (!response.ok) {
      if (response.status === 401) {
        const next = `${window.location.pathname}${window.location.hash}`;
        window.location.assign(`/login?next=${encodeURIComponent(next)}`);
      }
      const detail = payload?.detail;
      const message = typeof detail === "string"
        ? detail
        : detail?.message || payload?.message || `请求失败（${response.status}）`;
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  async function logout() {
    try {
      await fetch("/auth/logout", {
        method: "POST",
        headers: { Accept: "application/json" }
      });
    } catch {
      // 即使网络失败也回到登录页；服务端会话仍会按过期时间失效。
    }
    window.location.assign("/login");
  }

  function toast(message, isError = false) {
    if (!message) return;
    els.toast.textContent = message;
    els.toast.classList.toggle("is-error", Boolean(isError));
    els.toast.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      els.toast.hidden = true;
    }, 4200);
  }

  function lastAssistantMessage(kind) {
    const messages = state.trip?.messages || [];
    const found = [...messages].reverse().find(
      (message) => message.role === "assistant" && (!kind || message.kind === kind)
    );
    return found?.content || "";
  }

  function weatherFor(date) {
    const result = state.trip?.tool_results?.weather;
    if (!result?.ok || !Array.isArray(result.data)) return null;
    return result.data.find((item) => item.date === date) || null;
  }

  function dayCost(day) {
    const attractions = (day.attractions || []).reduce(
      (sum, item) => sum + Number(item.ticket_yuan || 0), 0
    );
    const meals = (day.meals || []).reduce(
      (sum, item) => sum + Number(item.estimated_yuan || 0), 0
    );
    const hotel = Number(day.hotel?.estimated_yuan_per_night || 0);
    const transport = (day.transport || []).reduce(
      (sum, item) => sum + Number(item.estimated_yuan || 0), 0
    );
    return attractions + meals + hotel + transport;
  }

  function formatDate(value) {
    if (!value) return "日期待定";
    const [year, month, day] = String(value).split("-").map(Number);
    if (!year || !month || !day) return String(value);
    const date = new Date(year, month - 1, day);
    const weekdays = "日一二三四五六";
    return `${month}月${day}日 周${weekdays[date.getDay()]}`;
  }

  function formatDateTime(value) {
    if (!value) return "";
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    return date.toLocaleString("zh-CN", {
      month: "numeric",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit"
    });
  }

  function money(value) {
    const number = Number(value || 0);
    return number.toLocaleString("zh-CN");
  }

  function esc(value) {
    return String(value ?? "").replace(/[&<>"']/g, (char) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;"
    })[char]);
  }

  function cssEscape(value) {
    if (window.CSS && typeof window.CSS.escape === "function") {
      return window.CSS.escape(value);
    }
    return String(value).replace(/["\\]/g, "\\$&");
  }

  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/sw.js").catch(() => {
        // 离线能力不影响核心流程，注册失败时保持在线模式。
      });
    });
  }
})();
