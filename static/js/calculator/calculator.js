// 성인·소아 계산기 공통 화면 기능 (계산식은 drug.js / pediatric.js)
//  1) 토글: 환자 정보(나이·키·체중)는 그대로 두고 약물 카드만 바꿈. 모드는 주소(?mode=)와 브라우저에 기억
//  2) 종류 칩: 지금 모드의 약물 묶음(.cx-group)으로 바로 이동, 보고 있는 묶음 표시
//  3) 내 농도: 바꾼 조제 농도는 이 브라우저에 기억 (기본값으로 되돌리기 가능)
//  4) 범위 경고: 권장 범위(data-range)를 벗어나거나 농도가 기본값과 자릿수만큼 다르면 입력칸에 경고
//  5) 한눈에 보기: 카드 압축(설정은 한 줄 요약 · 결과는 위로), 벽돌 배치, 약 이름 검색, 즐겨찾기,
//     카드/표 보기 전환 (마지막에 쓴 방식을 기억)
(function () {
  const root = document.querySelector(".calc");
  const buttons = root.querySelectorAll(".cx-mode-btn");
  const hint = document.getElementById("modeHint");
  const chips = document.getElementById("calcChips");
  const concNote = document.getElementById("concNote");
  const TITLES = { adult: "Drug Calculator", ped: "Pediatric Calculator" };
  const GRID = { adult: "adultGrid", ped: "drugGrid" };
  const PED_AGE = 15;          // 이보다 어리면 성인 모드에서 소아 모드를 권함
  const CONC_KEY = "calc-conc-v1";
  const FAR = 5;               // 권장 범위에서 이 배수 이상 벗어나면 자릿수 실수로 보고 빨간 경고
  const CONC_FAR = 10;         // 농도는 희석해 쓰는 경우가 많아(예: Ketamine 50→10) 자릿수 하나(10배)부터만
  let ready = false;

  // ---------- 저장 (막혀 있어도 계산기는 그대로 동작) ----------
  function load(key, fallback) {
    let v = null;
    try { v = localStorage.getItem(key); } catch (e) { return fallback; }
    if (v === null) return fallback;
    try { return JSON.parse(v); } catch (e) { return v; }   // 예전에 글자 그대로 저장한 값 (calc-mode)
  }
  function save(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* 저장 못 해도 동작 */ }
  }

  const currentGrid = () => document.getElementById(GRID[root.dataset.mode]);

  // ---------- 1) 토글 ----------
  function updateHint() {
    const age = parseFloat(document.getElementById("age").value);
    hint.hidden = !(root.dataset.mode === "adult" && age >= 0 && age < PED_AGE);
  }

  function calculate() {
    if (root.dataset.mode === "ped") window.PedCalc.calculateAll();
    else window.AdultCalc.calculateAll();
  }

  function setMode(mode, opts) {
    mode = mode === "ped" ? "ped" : "adult";
    root.dataset.mode = mode;
    buttons.forEach((b) => b.setAttribute("aria-selected", String(b.dataset.mode === mode)));
    document.title = TITLES[mode] + " · ANExUS";
    if (!(opts && opts.initial)) {
      const url = new URL(window.location.href);
      url.searchParams.set("mode", mode);
      history.replaceState(null, "", url);
      save("calc-mode", mode);
      if (document.getElementById("weight").value) calculate();
    }
    updateHint();
    if (ready) { applySearch(); buildChips(); updateConcNote(); layoutAll(); }
  }

  // ---------- 2) 종류 칩 ----------
  function buildChips() {
    const groups = [...currentGrid().querySelectorAll(".cx-group")].filter((g) => !g.hidden && !g.classList.contains("is-filtered-out"));
    chips.innerHTML = groups.map((g) =>
      `<button type="button" class="cx-chip" data-cat="${g.dataset.cat}" data-target="${g.id}">` +
      `${g.dataset.label}<small>${g.querySelectorAll(".cx-card:not(.cx-la-sum):not([hidden])").length}</small></button>`).join("");
    markActiveChip();
  }

  function markActiveChip() {
    const groups = [...currentGrid().querySelectorAll(".cx-group")].filter((g) => !g.hidden && !g.classList.contains("is-filtered-out"));
    const line = chips.getBoundingClientRect().bottom + 24;
    let active = groups[0];
    groups.forEach((g) => { if (g.getBoundingClientRect().top <= line) active = g; });
    // 페이지 끝이라 마지막 묶음이 위로 못 올라오면, 화면에 들어온 마지막 묶음을 표시
    if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 4) {
      groups.forEach((g) => { if (g.getBoundingClientRect().top < window.innerHeight * 0.6) active = g; });
    }
    chips.querySelectorAll(".cx-chip").forEach((c) => {
      const on = active && c.dataset.target === active.id;
      c.classList.toggle("is-active", on);
      if (on && chips.scrollWidth > chips.clientWidth) {
        // 모바일: 칩 줄이 가로로 넘치면 보고 있는 칩이 보이게
        const left = c.offsetLeft - chips.clientWidth / 2 + c.clientWidth / 2;
        chips.scrollTo({ left, behavior: "smooth" });
      }
    });
  }

  chips.addEventListener("click", (e) => {
    const chip = e.target.closest(".cx-chip");
    if (!chip) return;
    const group = document.getElementById(chip.dataset.target);
    const top = group.getBoundingClientRect().top + window.scrollY - chips.getBoundingClientRect().height
      - (parseFloat(getComputedStyle(chips).top) || 0) - 8;
    window.scrollTo({ top, behavior: "smooth" });
  });

  let scrollTick = false;
  window.addEventListener("scroll", () => {
    if (scrollTick) return;
    scrollTick = true;
    requestAnimationFrame(() => { scrollTick = false; markActiveChip(); });
  }, { passive: true });

  // ---------- 3) 내 농도 ----------
  const isConc = (el) => el.matches && el.matches(".cx-groups input[id$='_conc']");
  const concInputs = () => [...root.querySelectorAll(".cx-groups input[id$='_conc']")];

  function storeConc(input) {
    const saved = load(CONC_KEY, {});
    const value = parseFloat(input.value);
    if (!(value > 0) || value === parseFloat(input.defaultValue)) delete saved[input.id];
    else saved[input.id] = value;
    save(CONC_KEY, saved);
    updateConcNote();
  }

  function updateConcNote() {
    const n = currentGrid().querySelectorAll(".cx-input.is-custom").length;
    document.getElementById("concCount").textContent = n;
    concNote.hidden = n === 0;
  }

  function resetConc() {
    const saved = load(CONC_KEY, {});
    currentGrid().querySelectorAll(".cx-groups input[id$='_conc']").forEach((input) => {
      input.value = input.defaultValue;
      delete saved[input.id];
      checkAndSummarize(input);
    });
    save(CONC_KEY, saved);
    updateConcNote();
    window.AdultCalc.updateMixes();
    window.PedCalc.updateMixes();
    if (root.dataset.mode === "ped" || document.getElementById("weight").value) calculate();
  }
  document.getElementById("concReset").addEventListener("click", resetConc);

  // ---------- 4) 범위 경고 ----------
  const num = (x) => String(+x.toFixed(4));

  function warnBox(input) {
    const wrap = input.closest(".cx-input");
    let box = wrap.nextElementSibling;
    if (!box || !box.classList.contains("cx-warn")) {
      box = document.createElement("p");
      box.className = "cx-warn";
      box.setAttribute("role", "status");
      wrap.after(box);
    }
    return box;
  }

  function checkInput(input) {
    const wrap = input.closest(".cx-input");
    if (!wrap) return;
    const value = parseFloat(input.value);
    let level = "", text = "";
    if (input.dataset.range && value > 0) {
      const [lo, hi] = input.dataset.range.split(",").map(Number);
      if (value > hi * FAR || value < lo / FAR) {
        level = "danger";
        text = `권장 ${num(lo)}–${num(hi)} 에서 크게 벗어났어요 · 자릿수 확인`;
      } else if (value > hi || value < lo) {
        level = "warn";
        text = `권장 범위 ${num(lo)}–${num(hi)} 밖이에요`;
      }
    }
    if (isConc(input)) {
      const def = parseFloat(input.defaultValue);
      const custom = value > 0 && value !== def;
      wrap.classList.toggle("is-custom", custom);
      if (custom && (value >= def * CONC_FAR || value <= def / CONC_FAR)) {
        level = "danger";
        text = `기본 농도 ${num(def)} 의 ${num(value / def)}배예요 · 자릿수 확인`;
      }
    }
    wrap.classList.toggle("is-warn", level === "warn");
    wrap.classList.toggle("is-danger", level === "danger");
    const existing = wrap.nextElementSibling && wrap.nextElementSibling.classList.contains("cx-warn")
      ? wrap.nextElementSibling : null;
    if (!level) { if (existing) existing.remove(); return; }
    const box = existing || warnBox(input);
    box.className = "cx-warn is-" + level;
    box.innerHTML = `<i class="fas fa-exclamation-${level === "danger" ? "circle" : "triangle"}"></i> ${text}`;
  }
  function checkAndSummarize(input) {
    checkInput(input);
    const card = input.closest(".cx-card");
    if (card) setSummary(card);
  }

  root.addEventListener("input", (e) => {
    if (!e.target.matches(".cx-groups input")) return;
    checkAndSummarize(e.target);
    if (isConc(e.target)) storeConc(e.target);
  });
  root.addEventListener("change", (e) => {   // 소아 농도 설정 창에서 저장한 값
    if (!isConc(e.target)) return;
    checkAndSummarize(e.target);
    storeConc(e.target);
  });

  // ---------- 5) 한눈에 보기: 카드 압축 · 벽돌 배치 · 검색 · 즐겨찾기 ----------
  // 카드 HTML(성인 템플릿 · 소아 pediatric.js)은 그대로 두고, 시작할 때 모양만 바꿈:
  //  제목 → (설정 한 줄 요약 ✏️ · 누르면 농도·용량 입력과 MIX·설명이 펼쳐짐) → 결과
  //  사용량(국소마취제)·Epinephrine 체크처럼 매번 바꾸는 칸과 소아 연령 경고는 접지 않음
  const FAV_KEY = "calc-fav-v1";
  const unitOf = (label) => {
    const m = /\(([^)]+)\)\s*$/.exec(label);
    return m ? m[1] : label.trim();
  };

  function setSummary(card) {
    const set = card.querySelector(":scope > .cx-set");
    if (!set) return;
    const parts = [...set.querySelectorAll(".cx-input")].map((wrap) => {
      const input = wrap.querySelector("input");
      const label = wrap.querySelector("label");
      if (!input || !label) return "";
      const unit = unitOf(label.textContent);
      const value = input.value === "" ? "-" : input.value;
      const cls = wrap.classList.contains("is-danger") ? "is-danger"
        : wrap.classList.contains("is-warn") ? "is-warn"
        : wrap.classList.contains("is-custom") ? "is-custom" : "";
      const text = unit === "%" ? `${value}%` : `${value} ${unit}`;
      return `<span class="cx-set-v ${cls}">${text.replace(/</g, "&lt;")}</span>`;
    }).filter(Boolean);
    const box = set.querySelector(".cx-set-vals");
    box.innerHTML = parts.length ? parts.join('<i class="cx-set-dot">·</i>') : '<span class="cx-set-v">설명 보기</span>';
    const danger = !!set.querySelector(".cx-input.is-danger");
    set.classList.toggle("has-danger", danger);
    set.classList.toggle("has-warn", !danger && !!set.querySelector(".cx-input.is-warn"));
    if (danger && !set.open) set.open = true;   // 자릿수 실수 경고는 접혀 있어도 바로 보이게
  }

  function compactCard(card) {
    if (card.querySelector(":scope > .cx-set")) return;
    const head = card.querySelector(":scope > .cx-card-head");
    const results = card.querySelector(":scope > .cx-results");
    if (!head) return;
    // 약 이름: 누르면 사진 + MIX 조제법 창 (성인 카드의 onclick="AdultCalc.openDrugModal('id')" 에서 사진 id 만 가져옴)
    const h3 = head.querySelector("h3");
    if (h3) {
      const m = /openDrugModal\('(\w+)'\)/.exec(h3.getAttribute("onclick") || "");
      if (m) h3.dataset.img = m[1];
      h3.removeAttribute("onclick");
      h3.setAttribute("role", "button");
      h3.tabIndex = 0;
      h3.title = "사진 · MIX 조제법 보기";
    }
    // 매번 바꾸는 칸은 펼침 밖으로 (국소마취제 사용량 · Epinephrine)
    const quick = document.createElement("div");
    quick.className = "cx-quick";
    card.querySelectorAll(".cx-check, .cx-input").forEach((el) => {
      if (el.classList.contains("cx-check") || el.querySelector("input[id$='_used']")) quick.appendChild(el);
    });
    const set = document.createElement("details");
    set.className = "cx-set";
    set.innerHTML = '<summary><span class="cx-set-vals"></span><i class="fas fa-pen cx-set-pen" aria-hidden="true"></i></summary>';
    const inner = document.createElement("div");
    inner.className = "cx-set-body";
    [...card.children].forEach((el) => {
      if (el === head || el === results || el.classList.contains("cx-age")) return;
      inner.appendChild(el);
    });
    set.appendChild(inner);
    head.after(set);
    if (quick.children.length) set.after(quick);
    const ageFlag = card.querySelector(":scope > .cx-age");
    if (results) (quick.children.length ? quick : set).after(results);
    if (ageFlag && results) results.after(ageFlag);
    // 즐겨찾기 별
    const star = document.createElement("button");
    star.type = "button";
    star.className = "cx-star";
    star.title = "즐겨찾기 (맨 위에 모아 보기)";
    star.setAttribute("aria-label", "즐겨찾기");
    star.innerHTML = '<i class="fas fa-star"></i>';
    head.appendChild(star);
    setSummary(card);
  }

  // 벽돌 배치: 같은 줄 카드 높이를 맞추지 않고 빈틈 없이 (읽는 순서는 왼쪽→오른쪽 그대로)
  const ROW = 4;
  function layoutCard(card) {
    const grid = card.parentElement;
    if (!grid || !grid.classList.contains("cx-grid")) return;
    if (root.classList.contains("is-table")) { card.style.gridRowEnd = ""; return; }   // 표 보기: 한 줄씩
    const gap = parseFloat(getComputedStyle(grid).columnGap) || 0;
    const h = card.getBoundingClientRect().height;
    card.style.gridRowEnd = h ? `span ${Math.ceil((h + gap) / ROW)}` : "";
  }
  const sizer = "ResizeObserver" in window
    ? new ResizeObserver((entries) => entries.forEach((e) => layoutCard(e.target))) : null;

  // 즐겨찾기: 별을 누른 카드는 맨 위 '즐겨찾기' 묶음으로 옮김 (모드별로 이 브라우저에 기억)
  const cardKey = (card) => {
    const h3 = card.querySelector(".cx-card-head h3");
    return (h3 ? h3.textContent : "").replace(/\s+/g, " ").trim();
  };
  const homes = new Map();   // 카드 → 원래 자리 표시 (즐겨찾기 해제 시 되돌아감)

  function favSection(groupsEl) {
    let sec = groupsEl.querySelector(":scope > .cx-fav");
    if (!sec) {
      sec = document.createElement("section");
      sec.className = "cx-group cx-fav";
      sec.id = groupsEl.id + "-fav";
      sec.dataset.cat = "fav";
      sec.dataset.label = "★ 즐겨찾기";
      sec.innerHTML = '<h2 class="cx-group-title"><i class="fas fa-star"></i> 즐겨찾기 <small>별을 다시 누르면 원래 자리로</small></h2><div class="cx-grid"></div>';
      groupsEl.prepend(sec);
    }
    return sec;
  }

  function applyFavs(groupsEl) {
    const mode = groupsEl.id === GRID.ped ? "ped" : "adult";
    const favs = load(FAV_KEY, {})[mode] || [];
    const sec = favSection(groupsEl);
    const favGrid = sec.querySelector(".cx-grid");
    groupsEl.querySelectorAll(".cx-card").forEach((card) => {
      if (!homes.has(card)) {
        const mark = document.createComment("cx-home");
        card.before(mark);
        homes.set(card, mark);
      }
      const on = favs.includes(cardKey(card));
      card.classList.toggle("is-fav", on);
      const star = card.querySelector(".cx-star");
      if (star) star.setAttribute("aria-pressed", String(on));
      if (on && card.parentElement !== favGrid) favGrid.appendChild(card);
      if (!on && card.parentElement === favGrid) homes.get(card).after(card);
    });
    // 즐겨찾기 순서 = 누른 순서
    favs.forEach((key) => {
      const card = [...favGrid.children].find((c) => cardKey(c) === key);
      if (card) favGrid.appendChild(card);
    });
    sec.hidden = !favGrid.children.length;
    favGrid.querySelectorAll(".cx-card").forEach(layoutCard);
  }

  function toggleFav(card) {
    const groupsEl = card.closest(".cx-groups");
    const mode = groupsEl.id === GRID.ped ? "ped" : "adult";
    const all = load(FAV_KEY, {});
    const list = all[mode] || [];
    const key = cardKey(card);
    all[mode] = list.includes(key) ? list.filter((k) => k !== key) : list.concat(key);
    save(FAV_KEY, all);
    applyFavs(groupsEl);
    applySearch();
    buildChips();
    layoutAll();
  }

  // 약 이름 → 사진 + MIX 조제법 (카드 안의 MIX 는 숨기고 여기서만 보여줌 · 지금 입력한 농도 기준)
  function openInfo(card) {
    const h3 = card.querySelector(".cx-card-head h3");
    const mixes = [...card.querySelectorAll(".cx-mix")].map((d) => {
      const body = d.querySelector(":scope > div");
      if (!body || !body.innerHTML.trim()) return "";
      const head = [...d.querySelector("summary").childNodes].map((n) => n.textContent).join(" ").replace(/\s+/g, " ").trim();
      return `<section class="cx-mix cx-mix-open"><h3 class="cx-mix-title">${head}</h3>${body.innerHTML}</section>`;
    }).join("");
    const html = mixes ? `<div class="cx-modal-mix">${mixes}</div>`
      : '<p class="cx-modal-nomix">이 약은 따로 희석하지 않아요 (조제법 없음)</p>';
    window.AdultCalc.openDrugModal(h3.dataset.img || "", { title: h3.textContent.trim(), html });
  }

  root.addEventListener("click", (e) => {
    const star = e.target.closest(".cx-star");
    if (star) { e.preventDefault(); toggleFav(star.closest(".cx-card")); return; }
    const name = e.target.closest(".cx-card-head h3");
    if (name) openInfo(name.closest(".cx-card"));
  });
  root.addEventListener("keydown", (e) => {
    const name = e.target.closest && e.target.closest(".cx-card-head h3");
    if (name && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); openInfo(name.closest(".cx-card")); }
  });

  // 검색: 약 이름 일부로 카드 거르기 (칩 줄 맨 앞)
  const search = document.createElement("div");
  search.className = "cx-search";
  search.innerHTML = '<label class="cx-search-box"><i class="fas fa-search" aria-hidden="true"></i><input type="search" id="calcSearch" placeholder="약 이름 검색" autocomplete="off" aria-label="약 이름 검색" /></label>';
  const searchInput = search.querySelector("input");
  const empty = document.createElement("p");
  empty.className = "cx-empty";
  empty.hidden = true;

  function applySearch() {
    const q = searchInput.value.trim().toLowerCase().replace(/\s+/g, " ");
    const grid = currentGrid();
    let shown = 0;
    grid.querySelectorAll(".cx-card").forEach((card) => {
      const hit = !q || card.querySelector(".cx-card-head h3").textContent.toLowerCase().includes(q);
      card.hidden = !hit;
      if (hit && !card.classList.contains("cx-la-sum")) shown += 1;
    });
    grid.querySelectorAll(".cx-group").forEach((g) => {
      const any = [...g.querySelectorAll(".cx-card")].some((c) => !c.hidden);
      g.classList.toggle("is-filtered-out", !any);
    });
    root.classList.toggle("is-searching", !!q);
    empty.hidden = !(q && !shown);
    empty.textContent = `'${searchInput.value.trim()}' 에 맞는 약이 없어요`;
    grid.after(empty);
  }
  searchInput.addEventListener("input", () => { applySearch(); buildChips(); layoutAll(); });
  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { searchInput.value = ""; searchInput.dispatchEvent(new Event("input")); }
  });

  function layoutAll() {
    requestAnimationFrame(() => root.querySelectorAll(".cx-grid > .cx-card").forEach(layoutCard));
  }

  // 보기 방식: 표(기본) / 카드. 마지막에 쓴 방식을 이 브라우저에 기억 (성인·소아 공통)
  const VIEW_KEY = "calc-view";
  const viewSwitch = document.createElement("div");
  viewSwitch.className = "cx-view";
  viewSwitch.setAttribute("role", "group");
  viewSwitch.setAttribute("aria-label", "보기 방식");
  viewSwitch.innerHTML =
    '<button type="button" data-view="card" title="카드로 보기"><i class="fas fa-th-large"></i><span>카드</span></button>' +
    '<button type="button" data-view="table" title="표로 보기 (약 하나가 한 줄)"><i class="fas fa-list"></i><span>표</span></button>';
  search.appendChild(viewSwitch);

  function setView(view, remember) {
    view = view === "table" ? "table" : "card";
    root.classList.toggle("is-table", view === "table");
    viewSwitch.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
    if (remember) save(VIEW_KEY, view);
    layoutAll();
    if (ready) markActiveChip();
  }
  viewSwitch.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-view]");
    if (b) setView(b.dataset.view, true);
  });

  function setupCards() {
    chips.before(search);
    setView(load(VIEW_KEY, "table"), false);   // 처음은 표 보기, 이후엔 마지막에 쓴 방식
    Object.values(GRID).forEach((id) => {
      const groupsEl = document.getElementById(id);
      groupsEl.querySelectorAll(".cx-card").forEach((card) => {
        compactCard(card);
        if (sizer) sizer.observe(card);
      });
      applyFavs(groupsEl);
    });
    root.classList.add("is-compact");
    layoutAll();
    window.addEventListener("resize", layoutAll);
  }

  // ---------- 시작 ----------
  buttons.forEach((b) => b.addEventListener("click", () => setMode(b.dataset.mode)));
  hint.addEventListener("click", () => setMode("ped"));
  document.getElementById("age").addEventListener("input", updateHint);

  // 주소에 mode 가 없으면 이 브라우저에서 마지막으로 쓴 모드
  let initial = root.dataset.mode;
  if (!new URLSearchParams(window.location.search).has("mode")) initial = load("calc-mode", initial);
  setMode(initial, { initial: true });

  // 소아 카드는 pediatric.js 가 DOMContentLoaded 에 그리므로 그 뒤에 (이 스크립트가 마지막에 등록됨)
  document.addEventListener("DOMContentLoaded", () => {
    const saved = load(CONC_KEY, {});
    concInputs().forEach((input) => {
      if (saved[input.id] > 0) input.value = saved[input.id];
    });
    setupCards();
    root.querySelectorAll(".cx-groups input").forEach(checkAndSummarize);
    window.AdultCalc.updateMixes();
    window.PedCalc.updateMixes();
    window.PedCalc.calculateAll();
    ready = true;
    applySearch();
    buildChips();
    updateConcNote();
  });

  window.CalcPage = { calculate, setMode };
})();
