/* DriveOps 管理界面 - 原生 JS，无框架，无 CDN。 */
(function () {
  "use strict";

  var T = window.I18N || {};

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function getCookie(name) {
    var parts = document.cookie.split(";");
    for (var i = 0; i < parts.length; i++) {
      var kv = parts[i].trim();
      var eq = kv.indexOf("=");
      if (eq > -1 && kv.slice(0, eq) === name) return decodeURIComponent(kv.slice(eq + 1));
    }
    return "";
  }

  function toast(message, kind) {
    var root = $("#toast-root");
    if (!root) return;
    var el = document.createElement("div");
    el.className = "toast" + (kind ? " " + kind : "");
    el.textContent = message;
    root.appendChild(el);
    setTimeout(function () { el.remove(); }, 3500);
  }

  /* ---------- 通用确认弹窗：全站高危动作统一走设计过的模态弹窗，不用浏览器原生 confirm ---------- */
  var ConfirmDialog = (function () {
    var pendingAction = null;
    function open(opts) {
      var backdrop = $("#confirm-backdrop");
      if (!backdrop) {
        // 极端兜底：弹窗未渲染时不阻塞操作
        if (window.confirm(opts.message || "")) opts.onConfirm();
        return;
      }
      var title = $("#confirm-title");
      var message = $("#confirm-message");
      var okBtn = $("#confirm-ok-btn");
      if (title) title.textContent = opts.title || T["confirm.title"] || "确认操作";
      if (message) message.textContent = opts.message || "";
      if (okBtn) {
        okBtn.textContent = opts.confirmText || T["common.confirm"] || "确认";
        okBtn.className = "btn " + (opts.danger === false ? "primary" : "danger danger-soft");
        setTimeout(function () { okBtn.focus(); }, 0);
      }
      pendingAction = opts.onConfirm || null;
      backdrop.hidden = false;
    }
    function close() {
      var backdrop = $("#confirm-backdrop");
      if (backdrop) backdrop.hidden = true;
      pendingAction = null;
    }
    function bind() {
      var backdrop = $("#confirm-backdrop");
      if (!backdrop) return;
      var okBtn = $("#confirm-ok-btn");
      if (okBtn) okBtn.addEventListener("click", function () {
        if (okBtn.disabled) return;
        var action = pendingAction;
        close();
        if (action) action();
      });
      backdrop.addEventListener("click", function (e) {
        if (e.target === backdrop) close();
      });
    }
    return { open: open, close: close, bind: bind };
  })();

  /* ---------- 主题切换（localStorage 持久化，无显式选择时跟随系统）---------- */
  function storedTheme() {
    try {
      var saved = window.localStorage.getItem("driveops_theme");
      return saved === "light" || saved === "dark" ? saved : "";
    } catch (e) {
      return "";
    }
  }
  function currentTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }
  function syncThemeToggle() {
    var dark = currentTheme() === "dark";
    var label = dark ? (T["theme.to_light"] || "switch to light theme") : (T["theme.to_dark"] || "switch to dark theme");
    $all('[data-action="toggle-theme"]').forEach(function (btn) {
      btn.setAttribute("aria-label", label);
      btn.setAttribute("title", label);
      btn.setAttribute("aria-pressed", dark ? "true" : "false");
    });
  }
  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    syncThemeToggle();
  }
  function initTheme() {
    syncThemeToggle();
    $all('[data-action="toggle-theme"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var next = currentTheme() === "dark" ? "light" : "dark";
        try { window.localStorage.setItem("driveops_theme", next); } catch (e) {}
        applyTheme(next);
      });
    });
    if (window.matchMedia) {
      var mq = window.matchMedia("(prefers-color-scheme: dark)");
      var onChange = function (e) { if (!storedTheme()) applyTheme(e.matches ? "dark" : "light"); };
      if (mq.addEventListener) mq.addEventListener("change", onChange);
      else if (mq.addListener) mq.addListener(onChange);
    }
  }

  var AUTH_FREE_URLS = ["/api/v1/auth/login", "/api/v1/auth/setup", "/api/v1/auth/csrf"];

  function api(method, url, body) {
    var opts = {
      method: method,
      credentials: "same-origin",
      headers: { "X-CSRF-Token": getCookie("driveops_csrf") }
    };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    return fetch(url, opts).then(function (res) {
      return res.json().catch(function () { throw { message: T["js.unexpected"] || "bad response", code: res.status }; });
    }).then(function (json) {
      if (!json || typeof json.ok !== "boolean") throw { message: T["js.unexpected"] || "bad response" };
      if (!json.ok) {
        if (json.code === 401 && AUTH_FREE_URLS.indexOf(url) === -1) {
          window.location.href = "/login";
          throw { message: json.error, code: 401 };
        }
        throw { message: json.error || "error", code: json.code };
      }
      return json.data;
    }, function () {
      throw { message: T["js.network"] || "network error" };
    });
  }

  /* ---------- 抽屉（drawer）---------- */
  function openDrawer(id) {
    var el = document.getElementById(id);
    if (!el) return;
    el.hidden = false;
    requestAnimationFrame(function () { el.classList.add("open"); });
    var first = el.querySelector("input:not([type=hidden]), select, textarea");
    if (first) setTimeout(function () { first.focus(); }, 200);
  }
  function closeDrawer(id) {
    var el = document.getElementById(id);
    if (!el) return;
    el.classList.remove("open");
    setTimeout(function () { el.hidden = true; }, 180);
  }
  function bindDrawerControls() {
    // 抽屉改为居中弹窗形态：把标题与表单包进卡片元素，抽屉容器本身作为遮罩层；
    // 点击遮罩空白处关闭（与确认弹窗交互一致）。
    $all(".drawer").forEach(function (drawer) {
      if (drawer.querySelector(".drawer-card")) return;
      var card = document.createElement("div");
      card.className = "drawer-card";
      while (drawer.firstChild) card.appendChild(drawer.firstChild);
      drawer.appendChild(card);
      drawer.addEventListener("click", function (e) {
        if (e.target === drawer) closeDrawer(drawer.id);
      });
    });
    $all("[data-open-drawer]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var drawer = document.getElementById(btn.getAttribute("data-open-drawer"));
        if (!drawer) return;
        var form = drawer.querySelector("form");
        var mode = btn.getAttribute("data-mode");
        if (mode === "create" && form) resetForm(form);
        if (mode === "edit" && btn.getAttribute("data-payload") && form) fillForm(form, btn);
        openDrawer(btn.getAttribute("data-open-drawer"));
      });
    });
    $all("[data-close-drawer]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        closeDrawer(btn.closest(".drawer").id);
      });
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        $all(".drawer.open").forEach(function (d) { closeDrawer(d.id); });
        $all(".modal-backdrop:not([hidden])").forEach(function (m) { m.hidden = true; });
      }
    });
  }

  // 卡片编辑抽屉：拉取本卡收益估算（GET /api/v1/cards/{id} 的 benefit 字段）。
  function fillCardBenefit(cardId) {
    var box = $("#card-benefit");
    if (!box) return;
    box.hidden = true;
    if (!cardId) return;
    api("GET", "/api/v1/cards/" + cardId).then(function (data) {
      var b = data && data.benefit;
      if (!b) return; // 无已结清挂卡订单：不显示收益区块
      $("#card-benefit-rows").textContent = b.order_count;
      $("#card-benefit-expected").textContent = b.expected_commission;
      $("#card-benefit-paid").textContent = b.paid_commission;
      $("#card-benefit-saved").textContent = b.saved;
      $("#card-benefit-payback").textContent = b.payback === null ? "—" : b.payback;
      box.hidden = false;
    }).catch(function () { /* 收益加载失败不打断编辑流程 */ });
  }

  function resetForm(form) {    form.reset();
    $all("input[type=hidden]", form).forEach(function (i) { i.value = ""; });
    var dup = $("#order-dup-warning");
    if (dup) { dup.hidden = true; }
    var benefit = $("#card-benefit");
    if (benefit) benefit.hidden = true;
    var drawer = form.closest(".drawer");
    if (drawer) {
      var title = drawer.querySelector(".drawer-head span");
      if (title && title.getAttribute("data-create")) title.textContent = title.getAttribute("data-create");
    }
  }

  function fillForm(form, btn) {
    var payload;
    try { payload = JSON.parse(btn.getAttribute("data-payload")); } catch (e) { return; }
    var drawer = form.closest(".drawer");
    var title = drawer ? drawer.querySelector(".drawer-head span") : null;
    if (title) {
      if (!title.getAttribute("data-create")) title.setAttribute("data-create", title.textContent);
      title.textContent = (T["common.edit"] || "编辑") + " · " + title.getAttribute("data-create");
    }
    var page = document.body.getAttribute("data-page");
    if (page === "platforms") {
      $("#platform-id").value = payload.id;
      $("#platform-name").value = payload.name;
      $("#platform-alias").value = payload.alias || "";
      $("#platform-rate").value = payload.commission_rate || "";
      $("#platform-sort").value = payload.sort_order || 0;
      $("#platform-remark").value = payload.remark || "";
      $("#platform-enabled").checked = !!payload.enabled;
    } else if (page === "shifts") {
      $("#shift-original-date").value = payload.work_date;
      $("#shift-date").value = payload.work_date;
      $("#shift-start").value = payload.start_time;
      $("#shift-end").value = payload.end_time;
      $("#shift-note").value = payload.note || "";
    } else if (page === "orders") {
      $("#order-id").value = payload.id;
      $("#order-shift").value = payload.shift_date;
      $("#order-platform").value = payload.platform_id;
      $("#order-accepted").value = payload.accepted_time;
      $("#order-completed").value = payload.completed_time || "";
      $("#order-amount").value = payload.amount;
      $("#order-received").value = payload.received_amount || "";
      $("#order-rebate").value = payload.rebate_amount || "";
      $("#order-fee").value = payload.platform_fee_amount || "";
      $("#order-card").value = payload.card_id || "";
      $("#order-note").value = payload.note || "";
      var dup = $("#order-dup-warning");
      if (dup) dup.hidden = true;
    } else if (form.id === "expense-form") {
      $("#expense-id").value = payload.id;
      $("#expense-date").value = payload.occurred_date;
      $("#expense-category").value = payload.category_id || "";
      $("#expense-amount").value = payload.amount;
      $("#expense-shift").value = payload.shift_date || "";
      $("#expense-note").value = payload.note || "";
    } else if (form.id === "expense-category-form") {
      $("#expense-category-id").value = payload.id;
      $("#expense-category-name").value = payload.name;
      $("#expense-category-sort").value = payload.sort_order || 0;
      $("#expense-category-remark").value = payload.remark || "";
      $("#expense-category-enabled").checked = !!payload.enabled;
    } else if (form.id === "card-form") {
      $("#card-id").value = payload.id;
      $("#card-platform").value = payload.platform_id;
      $("#card-type").value = payload.card_type_id || "";
      $("#card-tier").value = payload.discount_tier_id || "";
      $("#card-purchased").value = payload.purchased_date;
      $("#card-expires").value = payload.expires_date;
      $("#card-cost").value = payload.cost || "";
      $("#card-limit").value = payload.usage_limit === null ? "" : payload.usage_limit;
      $("#card-note").value = payload.note || "";
      fillCardBenefit(payload.id);
    } else if (form.id === "card-type-form") {
      $("#card-type-id").value = payload.id;
      $("#card-type-name").value = payload.name;
      $("#card-type-sort").value = payload.sort_order || 0;
      $("#card-type-remark").value = payload.remark || "";
      $("#card-type-enabled").checked = !!payload.enabled;
    } else if (form.id === "card-tier-form") {
      $("#card-tier-id").value = payload.id;
      $("#card-tier-name").value = payload.name;
      $("#card-tier-rate").value = payload.rate || "";
      $("#card-tier-sort").value = payload.sort_order || 0;
      $("#card-tier-remark").value = payload.remark || "";
      $("#card-tier-enabled").checked = !!payload.enabled;
    }
    var dupWarn = $("#order-dup-warning");
    if (dupWarn) dupWarn.hidden = true;
  }

  function bindGenericActions() {
    // 用户菜单
    var userBtn = $("#user-btn");
    var menu = $("#user-menu");
    if (userBtn && menu) {
      userBtn.addEventListener("click", function (e) {
        e.stopPropagation();
        menu.hidden = !menu.hidden;
      });
      document.addEventListener("click", function () { menu.hidden = true; });
    }
    // 移动端导航
    var toggle = $("#nav-toggle");
    var sidebar = $("#sidebar");
    var backdrop = $("#backdrop");
    if (toggle && sidebar) {
      toggle.addEventListener("click", function () {
        sidebar.classList.toggle("open");
        if (backdrop) backdrop.hidden = !sidebar.classList.contains("open");
      });
      if (backdrop) {
        backdrop.addEventListener("click", function () {
          sidebar.classList.remove("open");
          backdrop.hidden = true;
        });
      }
    }
    // 修改用户名 + 修改密码 + 退出登录
    $all('[data-action="change-username"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var modal = $("#username-backdrop");
        var input = $("#username-new");
        var err = $("#username-err");
        if (err) err.hidden = true;
        if (modal) modal.hidden = false;
        if (input) { input.focus(); input.select(); }
      });
    });
    var usernameForm = $("#username-form");
    if (usernameForm) {
      usernameForm.addEventListener("submit", function (e) {
        e.preventDefault();
        var err = $("#username-err");
        if (err) err.hidden = true;
        api("POST", "/api/v1/auth/username", {
          username: $("#username-new").value.trim()
        }).then(function () {
          $("#username-backdrop").hidden = true;
          toast(T["accounts.username_ok"] || "saved", "success");
          setTimeout(function () { window.location.reload(); }, 450);
        }).catch(function (ex) {
          if (err) { err.textContent = ex.message || "error"; err.hidden = false; }
        });
      });
    }
    $all('[data-action="change-password"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var modal = $("#pw-backdrop");
        if (modal) { modal.hidden = false; var f = $("#pw-current"); if (f) f.focus(); }
      });
    });
    $all('[data-action="logout"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        api("POST", "/api/v1/auth/logout").then(function () {
          window.location.href = "/login";
        }).catch(function () { window.location.href = "/login"; });
      });
    });
    $all("[data-close-modal]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var backdrop = btn.closest(".modal-backdrop");
        if (backdrop) { backdrop.hidden = true; }
      });
    });
    // 通用确认弹窗（全站高危动作共用）
    ConfirmDialog.bind();
    var pwBackdrop = $("#pw-backdrop");
    if (pwBackdrop) {
      pwBackdrop.addEventListener("click", function (e) {
        if (e.target === pwBackdrop) pwBackdrop.hidden = true;
      });
    }
  }

  /* ---------- 页面：登录 ---------- */
  function initLogin() {
    var form = $("#login-form");
    if (!form) return;
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var err = $("#auth-err");
      err.hidden = true;
      api("POST", "/api/v1/auth/login", {
        username: $("#login-username").value,
        password: $("#login-password").value
      }).then(function () {
        window.location.href = "/";
      }).catch(function (ex) {
        err.textContent = ex.message || (T["js.login_failed"] || "login failed");
        err.hidden = false;
      });
    });
  }

  /* ---------- 页面：初始化设置 ---------- */
  function initSetup() {
    var form = $("#setup-form");
    if (!form) return;
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var err = $("#auth-err");
      err.hidden = true;
      var pw = $("#setup-password").value;
      var pw2 = $("#setup-password2").value;
      if (pw !== pw2) {
        err.textContent = T["js.pw_mismatch"] || "password mismatch";
        err.hidden = false;
        return;
      }
      api("POST", "/api/v1/auth/setup", {
        username: $("#setup-username").value,
        password: pw,
        display_name: $("#setup-display-name").value
      }).then(function () {
        window.location.href = "/";
      }).catch(function (ex) {
        err.textContent = ex.message || "error";
        err.hidden = false;
      });
    });
  }

  /* ---------- 页面：共用（修改密码弹窗）---------- */
  function initPasswordModal() {
    var form = $("#pw-form");
    if (!form) return;
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var err = $("#pw-err");
      err.hidden = true;
      var pw = $("#pw-new").value;
      if (pw !== $("#pw-new2").value) {
        err.textContent = T["js.pw_mismatch"] || "password mismatch";
        err.hidden = false;
        return;
      }
      api("POST", "/api/v1/auth/password", {
        current_password: $("#pw-current").value,
        new_password: pw
      }).then(function () {
        form.reset();
        $("#pw-backdrop").hidden = true;
        toast(T["pw.ok"] || "password updated", "success");
      }).catch(function (ex) {
        err.textContent = ex.message || "error";
        err.hidden = false;
      });
    });
  }

  /* ---------- 页面：平台 ---------- */
  function initPlatforms() {
    var form = $("#platform-form");
    if (!form) return;

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var id = $("#platform-id").value;
      var body = {
        name: $("#platform-name").value.trim(),
        alias: $("#platform-alias").value.trim(),
        commission_rate: $("#platform-rate").value.trim() || null,
        sort_order: parseInt($("#platform-sort").value || "0", 10) || 0,
        remark: $("#platform-remark").value.trim(),
        enabled: $("#platform-enabled").checked
      };
      var call = id
        ? api("PATCH", "/api/v1/platforms/" + id, body)
        : api("POST", "/api/v1/platforms", body);
      call.then(function () {
        toast(T["js.saved"] || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
      });
    });

    $all('[data-action="toggle-platform"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        api("PATCH", "/api/v1/platforms/" + item.id, { enabled: !item.enabled })
          .then(function () { window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });

    $all('[data-action="delete-platform"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        var msg = (T["platforms.delete_warn"] || "confirm delete?")
          .replace("{name}", item.name).replace("{n}", item.order_count);
        ConfirmDialog.open({
          message: msg,
          onConfirm: function () {
            api("DELETE", "/api/v1/platforms/" + item.id + "?confirm=true")
              .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });
  }

  /* ---------- 页面：班次 ---------- */
  function initShifts() {
    var form = $("#shift-form");
    if (!form) return;

    var params = new URLSearchParams(window.location.search);
    if (params.get("new") === "1") {
      $("#shift-date").value = params.get("date") || new Date().toISOString().slice(0, 10);
      openDrawer("shift-drawer");
    }

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var original = $("#shift-original-date").value;
      var body = {
        work_date: $("#shift-date").value,
        start_time: $("#shift-start").value,
        end_time: $("#shift-end").value,
        note: $("#shift-note").value.trim()
      };
      var call = original
        ? api("PATCH", "/api/v1/shifts/" + encodeURIComponent(original), body)
        : api("POST", "/api/v1/shifts", body);
      call.then(function () {
        toast(T["js.saved"] || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
      });
    });

    $all('[data-action="delete-shift"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        var msg = (T["shifts.delete_warn"] || "confirm delete?").replace("{n}", item.order_count);
        ConfirmDialog.open({
          message: msg,
          onConfirm: function () {
            api("DELETE", "/api/v1/shifts/" + encodeURIComponent(item.work_date) + "?confirm=true")
              .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });

    initShiftsBatch();
  }

  /* ---------- 页面：班次 · 整班批量录入 ---------- */
  var BATCH_START_ROWS = 3;

  function batchRowLabel(root) {
    var rows = $all("#batch-rows .batch-row");
    return rows.indexOf(root) + 1;
  }

  function refreshBatchRowLabels() {
    $all("#batch-rows .batch-row").forEach(function (row) {
      row.querySelector(".batch-row-label").textContent =
        (T["shifts.batch_row_label"] || "row {n}").replace("{n}", batchRowLabel(row));
    });
  }

  function addBatchRow() {
    var proto = document.getElementById("batch-row-proto");
    if (!proto) return;
    var node = proto.content.firstElementChild.cloneNode(true);
    $("#batch-rows").appendChild(node);
    refreshBatchRowLabels();
    var first = node.querySelector(".b-accepted");
    if (first) first.focus();
  }

  function resetBatchDrawer() {
    $("#batch-rows").innerHTML = "";
    $("#batch-dup-warning").hidden = true;
    var shiftSel = $("#batch-shift");
    shiftSel.value = "";
    shiftSel.disabled = false;
    for (var i = 0; i < BATCH_START_ROWS; i++) addBatchRow();
  }

  function collectBatchItems() {
    var items = [];
    $all("#batch-rows .batch-row").forEach(function (row) {
      var val = function (sel) { var el = row.querySelector(sel); return el ? el.value.trim() : ""; };
      var accepted = val(".b-accepted");
      var amount = val(".b-amount");
      var platform = val(".b-platform");
      // 完全空白的行直接忽略；只填了一部分的行保留提交，
      // 由服务端精确指出缺失的字段
      if (!accepted && !amount && !platform && !val(".b-received") && !val(".b-note")) return;
      items.push({
        platform_id: platform ? parseInt(platform, 10) : null,
        accepted_time: accepted,
        completed_time: val(".b-completed") || null,
        amount: amount,
        received_amount: val(".b-received") || null,
        card_id: val(".b-card") ? parseInt(val(".b-card"), 10) : null,
        note: val(".b-note"),
        confirm_duplicate: row.querySelector(".b-confirm").checked
      });
    });
    return items;
  }

  function initShiftsBatch() {
    var drawer = document.getElementById("batch-drawer");
    if (!drawer) return;

    $all('[data-action="batch-entry-new"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        resetBatchDrawer();
        openDrawer("batch-drawer");
      });
    });

    $all('[data-action="batch-entry"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        resetBatchDrawer();
        var sel = $("#batch-shift");
        var date = btn.getAttribute("data-date");
        // 下拉框只列出最近 100 个班次；更早的行把日期注入进来
        if (date && !sel.querySelector('option[value="' + date + '"]')) {
          var opt = document.createElement("option");
          opt.value = date;
          opt.textContent = date;
          sel.appendChild(opt);
        }
        sel.value = date;
        if (sel.value) sel.disabled = true;  // 从该行打开的固定班次，禁止修改
        openDrawer("batch-drawer");
      });
    });

    $("#batch-add-row").addEventListener("click", addBatchRow);

    // 事件委托：删除行 / 重新编号剩余行
    $("#batch-rows").addEventListener("click", function (e) {
      var btn = e.target.closest(".batch-remove");
      if (!btn) return;
      btn.closest(".batch-row").remove();
      if (!$all("#batch-rows .batch-row").length) addBatchRow();
      refreshBatchRowLabels();
    });

    $("#batch-form").addEventListener("submit", function (e) {
      e.preventDefault();
      var items = collectBatchItems();
      if (!items.length) {
        toast(T["err.batch_empty"] || "empty batch", "error");
        return;
      }
      var shiftDate = $("#batch-shift").value;
      if (!shiftDate) {
        toast(T["err.shift_date_required"] || "choose a shift", "error");
        return;
      }
      api("POST", "/api/v1/orders/batch", { shift_date: shiftDate, items: items })
        .then(function (result) {
          toast((T["js.saved"] || "saved") + " · " + result.created, "success");
          window.location.reload();
        })
        .catch(function (ex) {
          if (ex.code === 409) {
            $("#batch-dup-detail").textContent = ex.message;
            $("#batch-dup-warning").hidden = false;
            $all("#batch-rows .batch-confirm-wrap").forEach(function (el) { el.hidden = false; });
          } else {
            $("#batch-dup-warning").hidden = true;
          }
          toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
        });
    });
  }

  /* ---------- 页面：订单 ---------- */
  function initOrders() {
    var form = $("#order-form");
    if (!form) return;

    var params = new URLSearchParams(window.location.search);
    if (params.get("new") === "1" && params.get("shift_date")) {
      $("#order-shift").value = params.get("shift_date");
      openDrawer("order-drawer");
    } else if (params.get("new") === "1") {
      openDrawer("order-drawer");
    }

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var id = $("#order-id").value;
      var received = $("#order-received").value.trim();
      var rebate = $("#order-rebate").value.trim();
      var fee = $("#order-fee").value.trim();
      var body = {
        shift_date: $("#order-shift").value,
        platform_id: parseInt($("#order-platform").value, 10),
        accepted_time: $("#order-accepted").value,
        completed_time: $("#order-completed").value || null,
        amount: $("#order-amount").value.trim(),
        received_amount: received === "" ? null : received,
        rebate_amount: rebate === "" ? null : rebate,
        platform_fee_amount: fee === "" ? null : fee,
        card_id: $("#order-card").value ? parseInt($("#order-card").value, 10) : null,
        note: $("#order-note").value.trim()
      };
      if ($("#order-dup-warning") && !$("#order-dup-warning").hidden && $("#order-dup-confirm").checked) {
        body.confirm_duplicate = true;
      }
      var call = id
        ? api("PATCH", "/api/v1/orders/" + id, body)
        : api("POST", "/api/v1/orders", body);
      call.then(function () {
        toast(T["js.saved"] || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        if (ex.code === 409) {
          $("#order-dup-detail").textContent = ex.message;
          $("#order-dup-warning").hidden = false;
        }
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
      });
    });

    $all('[data-action="settle-order"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        $("#order-id").value = item.id;
        $("#order-shift").value = item.shift_date;
        $("#order-platform").value = item.platform_id;
        $("#order-accepted").value = item.accepted_time;
        $("#order-completed").value = item.completed_time || "";
        $("#order-amount").value = item.amount;
        $("#order-received").value = "";
        $("#order-rebate").value = item.rebate_amount || "";
        $("#order-fee").value = item.platform_fee_amount || "";
        $("#order-card").value = item.card_id || "";
        $("#order-note").value = item.note || "";
        var received = $("#order-received");
        if (received) received.focus();
        openDrawer("order-drawer");
      });
    });

    $all('[data-action="delete-order"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        ConfirmDialog.open({
          message: T["orders.delete_warn"] || "confirm delete?",
          onConfirm: function () {
            api("DELETE", "/api/v1/orders/" + item.id + "?confirm=true")
              .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });
  }

  /* ---------- 字典面板（支出类别 / 卡类型 / 折扣档）----------
     三者结构相同：id / name / [rate] / sort_order / remark / enabled，
     因此抽屉的提交 + 启停 + 删除绑定共用一个辅助函数。 */
  function bindDictPanel(opts) {
    var form = document.getElementById(opts.formId);
    if (!form) return;

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var id = $(opts.el.id).value;
      var body = {
        name: $(opts.el.name).value.trim(),
        sort_order: parseInt($(opts.el.sort).value || "0", 10) || 0,
        remark: $(opts.el.remark).value.trim(),
        enabled: $(opts.el.enabled).checked
      };
      if (opts.el.rate) body.rate = $(opts.el.rate).value.trim();
      var call = id ? api("PATCH", opts.apiBase + "/" + id, body) : api("POST", opts.apiBase, body);
      call.then(function () {
        toast(T["js.saved"] || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
      });
    });

    $all('[data-action="' + opts.toggleAction + '"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        api("PATCH", opts.apiBase + "/" + item.id, { enabled: !item.enabled })
          .then(function () { window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });

    $all('[data-action="' + opts.deleteAction + '"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        var msg = (T[opts.deleteWarnKey] || "confirm delete?")
          .replace("{name}", item.name).replace("{n}", item[opts.countField] || 0);
        ConfirmDialog.open({
          message: msg,
          onConfirm: function () {
            api("DELETE", opts.apiBase + "/" + item.id + "?confirm=true")
              .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });
  }

  /* ---------- 页面：支出 ---------- */
  function initExpenses() {
    var form = $("#expense-form");
    if (!form) return;

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var id = $("#expense-id").value;
      var body = {
        category_id: parseInt($("#expense-category").value, 10),
        occurred_date: $("#expense-date").value,
        amount: $("#expense-amount").value.trim(),
        shift_date: $("#expense-shift").value || null,
        note: $("#expense-note").value.trim()
      };
      var call = id
        ? api("PATCH", "/api/v1/expenses/" + id, body)
        : api("POST", "/api/v1/expenses", body);
      call.then(function () {
        toast(T["js.saved"] || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
      });
    });

    $all('[data-action="delete-expense"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        ConfirmDialog.open({
          message: T["expenses.delete_warn"] || "confirm delete?",
          onConfirm: function () {
            api("DELETE", "/api/v1/expenses/" + item.id + "?confirm=true")
              .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });

    bindDictPanel({
      formId: "expense-category-form",
      apiBase: "/api/v1/expense-categories",
      toggleAction: "toggle-expense-category",
      deleteAction: "delete-expense-category",
      deleteWarnKey: "expenses.category_delete_warn",
      countField: "expense_count",
      el: {
        id: "#expense-category-id", name: "#expense-category-name",
        sort: "#expense-category-sort", remark: "#expense-category-remark",
        enabled: "#expense-category-enabled"
      }
    });
  }

  /* ---------- 页面：卡 ---------- */
  function initCards() {
    var form = $("#card-form");
    if (!form) return;

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var id = $("#card-id").value;
      var limitRaw = $("#card-limit").value.trim();
      var body = {
        platform_id: parseInt($("#card-platform").value, 10),
        card_type_id: $("#card-type").value ? parseInt($("#card-type").value, 10) : null,
        discount_tier_id: $("#card-tier").value ? parseInt($("#card-tier").value, 10) : null,
        purchased_date: $("#card-purchased").value,
        expires_date: $("#card-expires").value,
        cost: $("#card-cost").value.trim() || null,
        usage_limit: limitRaw === "" ? null : parseInt(limitRaw, 10),
        note: $("#card-note").value.trim()
      };
      var call = id
        ? api("PATCH", "/api/v1/cards/" + id, body)
        : api("POST", "/api/v1/cards", body);
      call.then(function () {
        toast(T["js.saved"] || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
      });
    });

    $all('[data-action="delete-card"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        var msg = (T["cards.delete_warn"] || "confirm delete?").replace("{n}", item.usage_count || 0);
        ConfirmDialog.open({
          message: msg,
          onConfirm: function () {
            api("DELETE", "/api/v1/cards/" + item.id + "?confirm=true")
              .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });

    bindDictPanel({
      formId: "card-type-form",
      apiBase: "/api/v1/card-types",
      toggleAction: "toggle-card-type",
      deleteAction: "delete-card-type",
      deleteWarnKey: "cards.type_delete_warn",
      countField: "card_count",
      el: {
        id: "#card-type-id", name: "#card-type-name",
        sort: "#card-type-sort", remark: "#card-type-remark",
        enabled: "#card-type-enabled"
      }
    });

    bindDictPanel({
      formId: "card-tier-form",
      apiBase: "/api/v1/discount-tiers",
      toggleAction: "toggle-discount-tier",
      deleteAction: "delete-discount-tier",
      deleteWarnKey: "cards.tier_delete_warn",
      countField: "card_count",
      el: {
        id: "#card-tier-id", name: "#card-tier-name", rate: "#card-tier-rate",
        sort: "#card-tier-sort", remark: "#card-tier-remark",
        enabled: "#card-tier-enabled"
      }
    });
  }

  /* ---------- 页面：回收站 ---------- */
  function initTrash() {
    $all('[data-action="trash-restore"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var url = "/api/v1/trash/" + btn.getAttribute("data-entity") + "/" + btn.getAttribute("data-id") + "/restore";
        api("POST", url)
          .then(function () { toast(T["js.restored"] || "restored", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });
    $all('[data-action="trash-purge"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        ConfirmDialog.open({
          message: T["trash.purge_warn"] || "purge?",
          confirmText: T["trash.purge"] || T["confirm.ok"] || "确认",
          onConfirm: function () {
            var url = "/api/v1/trash/" + btn.getAttribute("data-entity") + "/" + btn.getAttribute("data-id") + "?confirm=true";
            api("DELETE", url)
              .then(function () { toast(T["js.purged"] || "purged", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });
  }

  /* ---------- 页面：审计 ---------- */
  function initAudit() {
    $all('[data-action="audit-detail"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item;
        try { item = JSON.parse(btn.getAttribute("data-payload")); } catch (e) { return; }
        var none = T["audit.no_snapshot"] || "-";
        $("#audit-detail-title").textContent = (item.action_label || item.action) + " · " + item.entity_label;
        $("#audit-detail-before").textContent = item.before ? JSON.stringify(item.before, null, 2) : none;
        $("#audit-detail-after").textContent = item.after ? JSON.stringify(item.after, null, 2) : none;
        openDrawer("audit-drawer");
      });
    });
  }

  /* ---------- 页面：备份 ---------- */
  function initBackup() {
    var form = $("#backup-import-form");
    var checkbox = $("#backup-import-confirm");
    var button = $("#backup-import-btn");
    var fileInput = $("#backup-import-file");
    if (checkbox && button) {
      checkbox.addEventListener("change", function () { button.disabled = !checkbox.checked; });
    }
    if (form) form.addEventListener("submit", function (e) {
      e.preventDefault();
      if (!checkbox || !checkbox.checked) return;
      var file = fileInput && fileInput.files && fileInput.files[0];
      if (!file) {
        toast(T["err.backup_empty"] || "no file", "error");
        return;
      }
      button.disabled = true;
      fetch("/api/v1/backup/import?confirm=true", {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRF-Token": getCookie("driveops_csrf"), "Content-Type": "application/octet-stream" },
        body: file
      }).then(function (res) {
        return res.json().catch(function () { throw { message: T["js.unexpected"] || "bad response", code: res.status }; });
      }).then(function (json) {
        if (!json || typeof json.ok !== "boolean") throw { message: T["js.unexpected"] || "bad response" };
        if (!json.ok) throw { message: json.error || "error" };
        toast((T["js.imported"] || "imported") + " · " + JSON.stringify(json.data.counts), "success");
        // 登录状态现在取决于快照的内容：旧会话已失效时，
        // 页面守卫会把我们送到 /login
        setTimeout(function () { window.location.href = "/backup"; }, 1500);
      }).catch(function (ex) {
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
        if (checkbox) button.disabled = !(checkbox && checkbox.checked);
      });
    });

    var createBtn = $("#backup-create-btn");
    if (createBtn) createBtn.addEventListener("click", function () {
      if (createBtn.disabled) return;
      createBtn.disabled = true;
      createBtn.textContent = T["backup.create_running"];
      api("POST", "/api/v1/backup/managed").then(function () {
        toast(T["backup.create_ok"], "success");
        window.location.reload();
      }).catch(function (ex) {
        toast(ex.message || T["err.backup_create_failed"], "error");
        createBtn.disabled = false;
        createBtn.textContent = T["backup.create_btn"];
      });
    });

    var scheduleForm = $("#backup-schedule-form");
    if (scheduleForm) {
      var modeSelect = $("#backup-schedule-mode");
      var syncScheduleMode = function () {
        var daily = modeSelect.value === "daily";
        var intervalField = $("#backup-interval-field");
        var dailyField = $("#backup-daily-field");
        if (intervalField) intervalField.hidden = daily;
        if (dailyField) dailyField.hidden = !daily;
        $all(".backup-mode-hint", scheduleForm).forEach(function (hint) {
          hint.hidden = hint.getAttribute("data-mode-hint") !== modeSelect.value;
        });
      };
      if (modeSelect) modeSelect.addEventListener("change", syncScheduleMode);
      scheduleForm.addEventListener("submit", function (e) {
        e.preventDefault();
        var saveBtn = $("#backup-schedule-save");
        if (saveBtn) saveBtn.disabled = true;
        api("PUT", "/api/v1/settings", {
          backup_schedule_enabled: !!$("#backup-schedule-enabled").checked,
          backup_schedule_mode: modeSelect ? modeSelect.value : "interval",
          backup_interval_hours: parseInt($("#backup-interval-hours").value, 10),
          backup_daily_time: ($("#backup-daily-time") && $("#backup-daily-time").value) || "03:00",
          backup_cleanup_enabled: !!$("#backup-cleanup-enabled").checked,
          backup_cleanup_interval_days: parseInt($("#backup-cleanup-interval-days").value, 10),
          backup_retention_days: parseInt($("#backup-retention-days").value, 10)
        }).then(function () {
          toast(T["js.saved"], "success");
          window.location.reload();
        }).catch(function (ex) {
          toast(T["js.save_failed"] + "：" + ex.message, "error");
          if (saveBtn) saveBtn.disabled = false;
        });
      });
    }

    var deleteBackdrop = $("#backup-delete-backdrop");
    var deleteAck = $("#backup-delete-confirm");
    var deleteBtn = $("#backup-delete-btn");
    var deleteName = $("#backup-delete-name");
    var deleteError = $("#backup-delete-error");
    var pendingBackupId = "";
    if (deleteAck && deleteBtn) {
      deleteAck.addEventListener("change", function () { deleteBtn.disabled = !deleteAck.checked; });
    }
    $all('[data-action="delete-backup"]').forEach(function (itemBtn) {
      itemBtn.addEventListener("click", function () {
        pendingBackupId = itemBtn.getAttribute("data-backup-id") || "";
        if (!pendingBackupId || !deleteBackdrop) return;
        if (deleteName) {
          deleteName.textContent = T["backup.delete_name"]
            .replace("{name}", pendingBackupId);
        }
        if (deleteAck) { deleteAck.checked = false; }
        if (deleteBtn) { deleteBtn.disabled = true; }
        if (deleteError) { deleteError.hidden = true; deleteError.textContent = ""; }
        deleteBackdrop.hidden = false;
      });
    });
    if (deleteBtn) deleteBtn.addEventListener("click", function () {
      if (!pendingBackupId || !deleteAck || !deleteAck.checked || deleteBtn.disabled) return;
      deleteBtn.disabled = true;
      if (deleteError) deleteError.hidden = true;
      api("DELETE", "/api/v1/backup/managed/" + encodeURIComponent(pendingBackupId) + "?confirm=true")
        .then(function () {
          toast(T["backup.delete_ok"], "success");
          window.location.reload();
        }).catch(function (ex) {
          if (deleteError) {
            deleteError.textContent = ex.message || T["js.unexpected"];
            deleteError.hidden = false;
          }
          deleteBtn.disabled = !deleteAck.checked;
        });
    });
  }

  /* ---------- 页面：账户 ---------- */
  function initAccounts() {
    var tokenForm = $("#token-form");
    if (!tokenForm) return;

    var tokenModal = $("#token-modal");
    $all('[data-action="change-display-name"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var modal = $("#display-name-backdrop");
        var input = $("#display-name-new");
        var err = $("#display-name-err");
        if (err) err.hidden = true;
        if (modal) modal.hidden = false;
        if (input) { input.focus(); input.select(); }
      });
    });
    var displayNameForm = $("#display-name-form");
    if (displayNameForm) {
      displayNameForm.addEventListener("submit", function (e) {
        e.preventDefault();
        var err = $("#display-name-err");
        if (err) err.hidden = true;
        api("POST", "/api/v1/auth/display-name", {
          display_name: $("#display-name-new").value.trim()
        }).then(function () {
          $("#display-name-backdrop").hidden = true;
          toast(T["accounts.display_name_ok"] || "saved", "success");
          setTimeout(function () { window.location.reload(); }, 450);
        }).catch(function (ex) {
          if (err) { err.textContent = ex.message || "error"; err.hidden = false; }
        });
      });
    }

    tokenForm.addEventListener("submit", function (e) {
      e.preventDefault();
      api("POST", "/api/v1/tokens", {
        name: $("#token-name").value.trim(),
        scope: $("#token-scope") ? $("#token-scope").value : "read"
      })
        .then(function (item) {
          tokenForm.reset();
          var pre = $("#token-plaintext");
          if (pre) pre.textContent = item.token;
          if (tokenModal) {
            tokenModal.hidden = false;
            // 列表已过期（缺少新 token）；等用户复制完一次性明文
            // 并关闭弹窗后再刷新。
            $all("[data-close-modal]", tokenModal).forEach(function (btn) {
              btn.addEventListener("click", function () { window.location.reload(); }, { once: true });
            });
            tokenModal.addEventListener("click", function (e) {
              if (e.target === tokenModal) window.location.reload();
            }, { once: true });
          } else {
            window.location.reload();
          }
        })
        .catch(function (ex) {
          toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
        });
    });

    $all('[data-action="revoke-token"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        ConfirmDialog.open({
          message: (T["accounts.token_revoke_warn"] || "revoke?").replace("{name}", item.name),
          confirmText: T["accounts.token_revoke"] || "吊销",
          onConfirm: function () {
            api("POST", "/api/v1/tokens/" + item.id + "/revoke")
              .then(function () { toast(T["js.revoked"] || "revoked", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });
    $all('[data-action="delete-token"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        var msg = (T["accounts.token_delete_warn"] || "confirm delete?").replace("{name}", item.name);
        ConfirmDialog.open({
          message: msg,
          onConfirm: function () {
            api("DELETE", "/api/v1/tokens/" + item.id + "?confirm=true")
              .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
              .catch(function (ex) { toast(ex.message, "error"); });
          }
        });
      });
    });
    var logoutOthers = $('[data-action="logout-others"]');
    if (logoutOthers) {
      logoutOthers.addEventListener("click", function () {
        var modal = $("#logout-others-backdrop");
        if (modal) modal.hidden = false;
        var confirmBtn = $('[data-action="confirm-logout-others"]');
        if (confirmBtn) setTimeout(function () { confirmBtn.focus(); }, 0);
      });
    }
    var confirmLogoutOthers = $('[data-action="confirm-logout-others"]');
    if (confirmLogoutOthers) {
      confirmLogoutOthers.addEventListener("click", function () {
        if (confirmLogoutOthers.disabled) return;
        confirmLogoutOthers.disabled = true;
        api("POST", "/api/v1/auth/logout-others")
          .then(function () {
            $("#logout-others-backdrop").hidden = true;
            toast(T["js.sessions_offline"] || "done", "success");
            window.location.reload();
          })
          .catch(function (ex) {
            confirmLogoutOthers.disabled = false;
            toast(ex.message, "error");
          });
      });
    }
  }

  /* ---------- 页面：系统设置 ---------- */
  function initSettings() {
    var form = $("#settings-form");
    if (!form) return;

    var tzInput = $("#settings-timezone");
    var warnInput = $("#settings-warn-days");
    var detectBtn = $("#settings-detect");
    if (detectBtn) {
      detectBtn.addEventListener("click", function () {
        var zone = "";
        try { zone = (Intl.DateTimeFormat().resolvedOptions().timeZone || ""); } catch (e) { /* 老浏览器无 Intl 时区数据 */ }
        if (zone && tzInput) {
          tzInput.value = zone;
          toast((T["settings.detected"] || "detected: {zone}").replace("{zone}", zone), "success");
        } else {
          toast(T["settings.detect_failed"] || "cannot detect timezone", "error");
        }
      });
    }

    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var warn = warnInput ? warnInput.value.trim() : "";
      api("PUT", "/api/v1/settings", {
        timezone: tzInput && tzInput.value.trim() ? tzInput.value.trim() : null,
        card_expiry_warn_days: warn === "" ? null : parseInt(warn, 10)
      }).then(function () {
        toast(T["js.saved"] || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T["js.save_failed"] || "save failed") + "：" + ex.message, "error");
      });
    });

    var checkBtn = $("#update-check-btn");
    var out = $("#update-check-result");
    var confirmBackdrop = $("#upgrade-confirm-backdrop");
    var confirmBtn = $("#upgrade-confirm-btn");
    var confirmErr = $("#upgrade-confirm-err");

    function openUpgradeConfirm(version, sourceDeployed) {
      if (!confirmBackdrop) return;
      var title = $("#upgrade-confirm-title");
      if (title) {
        title.textContent = (T["settings.upgrade_confirm_title"] || "确认升级到 v{version}？")
          .replace("{version}", version || "");
      }
      var gitWarn = $("#upgrade-git-warn");
      if (gitWarn) gitWarn.hidden = !sourceDeployed;
      if (confirmErr) { confirmErr.hidden = true; confirmErr.textContent = ""; }
      if (confirmBtn) {
        confirmBtn.disabled = false;
        confirmBtn.textContent = T["settings.upgrade_confirm_btn"] || "确认升级";
      }
      confirmBackdrop.hidden = false;
      if (confirmBtn) setTimeout(function () { confirmBtn.focus(); }, 0);
    }

    if (confirmBackdrop) {
      confirmBackdrop.addEventListener("click", function (e) {
        if (e.target === confirmBackdrop) confirmBackdrop.hidden = true;
      });
    }
    if (confirmBtn) {
      confirmBtn.addEventListener("click", function () {
        if (confirmBtn.disabled) return;
        if (confirmErr) { confirmErr.hidden = true; confirmErr.textContent = ""; }
        confirmBtn.disabled = true;
        confirmBtn.textContent = T["settings.upgrade_starting"] || "正在启动升级…";
        api("POST", "/api/v1/system/upgrade?confirm=true").then(function (data) {
          if (!data || !data.id) throw { message: T["js.unexpected"] || "bad response" };
          window.location.href = "/upgrade?task=" + encodeURIComponent(data.id);
        }).catch(function (ex) {
          confirmBtn.disabled = false;
          confirmBtn.textContent = T["settings.upgrade_confirm_btn"] || "确认升级";
          if (confirmErr) {
            confirmErr.textContent = ex.message || "error";
            confirmErr.hidden = false;
          }
        });
      });
    }

    if (checkBtn && out) {
      checkBtn.addEventListener("click", function () {
        checkBtn.disabled = true;
        out.hidden = true;
        api("GET", "/api/v1/system/update-check").then(function (data) {
          if (!data.checked) {
            out.textContent = T["update.disabled"] || "update check disabled";
          } else if (data.update_available) {
            // 发现新版本：事实（有新版本 + 发布页链接 + 立即升级入口）放主位
            out.textContent = (T["update.found"] || "new version {latest} (current {current})")
              .replace("{latest}", data.latest).replace("{current}", data.current);
            if (data.release_url && data.release_url.indexOf("https://") === 0) {
              var link = document.createElement("a");
              link.href = data.release_url;
              link.target = "_blank";
              link.rel = "noopener";
              link.textContent = T["update.open_release"] || "release page";
              link.className = "btn small";
              out.appendChild(document.createTextNode(" "));
              out.appendChild(link);
            }
            var upgradeBtn = document.createElement("button");
            upgradeBtn.type = "button";
            upgradeBtn.id = "upgrade-start-btn";
            upgradeBtn.className = "btn small primary";
            upgradeBtn.textContent = T["settings.upgrade_btn"] || "立即升级";
            upgradeBtn.addEventListener("click", function () { openUpgradeConfirm(data.latest, data.source_deployed); });
            out.appendChild(document.createTextNode(" "));
            out.appendChild(upgradeBtn);
          } else {
            out.textContent = (T["update.up_to_date"] || "up to date ({version})")
              .replace("{version}", data.current || data.latest || "");
          }
          out.hidden = false;
        }).catch(function (ex) {
          toast((T["update.check_failed"] || "check failed") + "：" + ex.message, "error");
        }).then(function () {
          checkBtn.disabled = false;
        });
      });
    }
  }

  /* ---------- 页面：在线升级进度界面 ---------- */
  function initUpgradePage() {
    var screen = $("#upgrade-screen");
    if (!screen) return;

    var taskId = screen.getAttribute("data-task") || "";
    var progressView = $("#upgrade-progress-view");
    var doneView = $("#upgrade-done-view");
    var failedView = $("#upgrade-failed-view");
    var fill = $("#upgrade-progress-fill");
    var percent = $("#upgrade-percent");
    var stageEl = $("#upgrade-stage");
    var targetEl = $("#upgrade-target-version");
    var bar = $("#upgrade-progressbar");
    var stepEls = $all(".upgrade-step", screen);
    var stages = ["preparing", "checking", "downloading", "verifying", "backing_up", "applying", "restarting"];
    var startedAt = Date.now();
    var finished = false;
    var lastProgress = 0;
    var pollTimer = null;

    function stageText(stage) {
      return T["upgrade.stage_" + stage] || stage;
    }
    function syncSteps(stage, allDone) {
      var activeIdx = stages.indexOf(stage);
      stepEls.forEach(function (li) {
        var idx = stages.indexOf(li.getAttribute("data-stage"));
        var isDone = allDone || (activeIdx >= 0 && idx >= 0 && idx < activeIdx);
        li.classList.toggle("done", isDone);
        li.classList.toggle("active", !allDone && idx >= 0 && idx === activeIdx);
      });
    }
    function setProgress(pct, stage, waiting) {
      pct = Math.max(0, Math.min(100, Number(pct) || 0));
      lastProgress = pct;
      if (fill) fill.style.width = pct + "%";
      if (percent) percent.textContent = Math.round(pct) + "%";
      if (bar) bar.setAttribute("aria-valuenow", String(Math.round(pct)));
      if (stageEl) {
        stageEl.textContent = waiting
          ? (T["upgrade.waiting_restart"] || stageText("restarting"))
          : stageText(stage);
      }
      syncSteps(stage, false);
    }
    function leaveTo(url) {
      if (screen.classList.contains("leaving")) return;
      screen.classList.add("leaving");
      setTimeout(function () { window.location.href = url; }, 380);
    }
    function showDone(data) {
      finished = true;
      if (pollTimer) clearTimeout(pollTimer);
      var target = data.target_version || data.current_version || "";
      if (targetEl && target) targetEl.textContent = "v" + target;
      setProgress(100, "done", false);
      syncSteps("done", true);
      if (progressView) progressView.hidden = true;
      if (failedView) failedView.hidden = true;
      if (doneView) doneView.hidden = false;
      var desc = $("#upgrade-done-desc");
      if (desc) {
        desc.textContent = (T["upgrade.done_desc"] || "已升级到 v{version}，点击下方按钮进入新系统。")
          .replace("{version}", target || "—");
        if (data.backup_file && T["upgrade.backup_retained"]) {
          desc.textContent += "\n" + T["upgrade.backup_retained"].replace("{name}", data.backup_file);
        }
      }
    }
    function showFailed(message) {
      finished = true;
      if (pollTimer) clearTimeout(pollTimer);
      if (progressView) progressView.hidden = true;
      if (doneView) doneView.hidden = true;
      if (failedView) failedView.hidden = false;
      var msg = $("#upgrade-error-message");
      if (msg) msg.textContent = message || T["upgrade.failed_default"] || "upgrade failed";
    }
    function render(data) {
      if (data.target_version && targetEl) targetEl.textContent = "v" + data.target_version;
      if (data.status === "succeeded") { showDone(data); return; }
      if (data.status === "failed") { showFailed(data.error); return; }
      setProgress(data.progress, data.stage || "preparing", false);
      // 下载阶段显示实时字节进度（无总长的更新源只显示已下载量）。
      if (data.stage === "downloading" && stageEl && data.downloaded_bytes != null) {
        var doneKb = Math.round((data.downloaded_bytes || 0) / 1024);
        var totalKb = data.total_bytes ? Math.round(data.total_bytes / 1024) + " KB" : "…";
        stageEl.textContent = (T["upgrade.download_progress"] || "downloading {done} KB / {total}")
          .replace("{done}", String(doneKb)).replace("{total}", totalKb);
      }
    }
    function schedule(ms) {
      if (finished) return;
      pollTimer = setTimeout(poll, ms);
    }
    function poll() {
      if (finished || !taskId) return;
      api("GET", "/api/v1/system/upgrade/" + encodeURIComponent(taskId)).then(function (data) {
        if (finished) return;
        if (data.status === "succeeded") { render(data); return; }
        if (data.status === "failed") { render(data); return; }
        render(data);
        schedule(500);
      }).catch(function (ex) {
        if (finished) return;
        if (ex && ex.code === 401) return;
        if (ex && ex.code === 404) { showFailed(ex.message || T["upgrade.task_missing"]); return; }
        // 服务重启期间网络会短暂中断：保留当前进度并等待新版本就绪。
        if (Date.now() - startedAt > 120000) {
          showFailed(T["upgrade.timeout"] || "upgrade timeout");
          return;
        }
        setProgress(Math.max(lastProgress, 92), "restarting", true);
        schedule(900);
      });
    }

    var enterBtn = $("#upgrade-enter-btn");
    if (enterBtn) enterBtn.addEventListener("click", function () { leaveTo("/"); });
    var backBtn = $("#upgrade-back-btn");
    if (backBtn) backBtn.addEventListener("click", function () { leaveTo("/settings"); });

    if (!taskId) {
      showFailed(T["upgrade.task_missing"]);
    } else {
      poll();
    }
  }

  /* ---------- 筛选控件自动提交（报表月份/年份选择后立即切换） ---------- */
  function bindAutoSubmit() {
    $all("[data-auto-submit]").forEach(function (el) {
      el.addEventListener("change", function () {
        var form = el.form || el.closest("form");
        if (!form) return;
        if (form.requestSubmit) form.requestSubmit();
        else form.submit();
      });
    });
  }

  /* ---------- 图表交互：结构化提示层、参考线/高亮、钻取与键盘导航、图例联动、分桶筛选、指标免刷新切换 ----------
     口径与金额全部在服务端计算并写入 data-tip / data-dates 等属性；本模块只渲染文本节点、
     移动 CSS 高亮状态与切换原生链接/URL，不做任何金额运算或阈值分桶。 */
  function initChartTooltips() {
    function fmt(key, params) {
      var tpl = T[key] || "";
      return tpl.replace(/\{(\w+)\}/g, function (m, name) {
        return params && params[name] !== undefined ? String(params[name]) : m;
      });
    }
    function isVisible(el) {
      return !!(el && el.getClientRects && el.getClientRects().length > 0);
    }
    function reduceMotion() {
      return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    }
    function animateNode(node, keyframes, options) {
      if (!node || reduceMotion() || typeof node.animate !== "function") return null;
      try { return node.animate(keyframes, options); } catch (err) { return null; }
    }

    // 预解析 tooltip 数据并移除 SVG 内 <title>，避免原生慢提示与自定义提示层双弹；
    // 无 data-tip 的旧结构回退读取 <title> 文本。
    $all("svg.chart-svg, svg.donut-svg").forEach(function (svg) {
      $all("title", svg).forEach(function (titleEl) { titleEl.remove(); });
    });
    $all("[data-tip], [data-chart-item], [data-donut-slice]").forEach(function (el) {
      var data = null;
      if (el.hasAttribute("data-tip")) {
        try {
          var parsed = JSON.parse(el.getAttribute("data-tip"));
          if (parsed && typeof parsed === "object") {
            data = {
              title: parsed.title || "",
              value: parsed.value || "",
              rows: Array.isArray(parsed.rows) ? parsed.rows : [],
              hint: parsed.hint || ""
            };
          }
        } catch (err) { data = null; }
      }
      if (!data) {
        var text = "";
        var titles = el.querySelectorAll("title");
        if (titles.length) text = titles[0].textContent;
        if (text) data = { title: "", value: text, rows: [], hint: "" };
      }
      if (data) {
        el._tipData = data;
        if (!el.getAttribute("aria-label") && data.title && data.value) {
          el.setAttribute("aria-label", data.title + " " + data.value);
        }
      }
    });

    // 单例多行 tooltip 节点：子节点一次创建，更新时只改 textContent，杜绝 HTML 注入。
    var tip = document.createElement("div");
    tip.className = "chart-tooltip";
    tip.id = "chart-tooltip";
    tip.setAttribute("role", "tooltip");
    var tipTitle = document.createElement("div");
    tipTitle.className = "chart-tip-title";
    var tipValue = document.createElement("div");
    tipValue.className = "chart-tip-value";
    var tipRows = document.createElement("div");
    tipRows.className = "chart-tip-rows";
    var tipHint = document.createElement("div");
    tipHint.className = "chart-tip-hint";
    var tipInner = document.createElement("div");
    tipInner.className = "chart-tip-inner";
    tipInner.appendChild(tipTitle);
    tipInner.appendChild(tipValue);
    tipInner.appendChild(tipRows);
    tipInner.appendChild(tipHint);
    tip.appendChild(tipInner);
    document.body.appendChild(tip);

    var activeEl = null;
    var lastTipEl = null;
    var describedEl = null;
    var tableHoverEl = null;
    var selectedBandKey = null;
    var lastBandKeyToggleAt = 0;
    var highlightedRows = [];

    function renderTipData(data) {
      tipTitle.textContent = data.title || "";
      tipValue.textContent = data.value || "";
      tipRows.textContent = "";
      (data.rows || []).forEach(function (pair) {
        if (!pair || pair.length < 2) return;
        var row = document.createElement("div");
        row.className = "chart-tip-row";
        var k = document.createElement("span");
        k.className = "chart-tip-row-k";
        k.textContent = pair[0];
        var v = document.createElement("span");
        v.className = "chart-tip-row-v";
        v.textContent = pair[1];
        row.appendChild(k);
        row.appendChild(v);
        tipRows.appendChild(row);
      });
      tipHint.textContent = data.hint || "";
    }

    function anchorPoint(anchorEl, ev) {
      var x = null;
      var y = null;
      var ax = anchorEl.getAttribute("data-ax");
      var ay = anchorEl.getAttribute("data-ay");
      var svg = anchorEl.ownerSVGElement;
      if (ax !== null && ay !== null && svg && svg.getScreenCTM && svg.createSVGPoint) {
        try {
          var pt = svg.createSVGPoint();
          pt.x = parseFloat(ax);
          pt.y = parseFloat(ay);
          var sp = pt.matrixTransform(svg.getScreenCTM());
          x = sp.x;
          y = sp.y;
        } catch (err) { x = null; y = null; }
      }
      if (x === null && anchorEl.hasAttribute("data-donut-legend")) {
        var lrect = anchorEl.getBoundingClientRect();
        x = lrect.left + lrect.width / 2;
        y = lrect.top;
      }
      if (x === null && ev && ev.type !== "focusin" && (ev.clientX || ev.clientY)) {
        x = ev.clientX;
        y = ev.clientY;
      }
      if (x === null) {
        var fallbackSvg = anchorEl.closest("svg") || anchorEl;
        var rect = fallbackSvg.getBoundingClientRect();
        x = rect.left + rect.width / 2;
        y = rect.top + 12;
      }
      return { x: x, y: y };
    }

    function positionTip(anchorEl, ev, instant) {
      var point = anchorPoint(anchorEl, ev);
      var x = point.x;
      var y = point.y;

      // width/height 不受 translate3d 影响，可直接读取用于边界钳制。
      var box = tip.getBoundingClientRect();
      var w = box.width;
      var h = box.height;
      var minLeft = 8;
      var maxLeft = Math.max(minLeft, window.innerWidth - w - 8);
      var left = Math.min(maxLeft, Math.max(minLeft, x - w / 2));
      var top = y - h - 12;
      if (top < 8) top = y + 16;
      if (top + h > window.innerHeight - 8) top = Math.max(8, window.innerHeight - h - 8);

      // 首次出现或滚动跟随时瞬时落位（不从屏外飞入），其余在相邻数据点间平滑滑行。
      if (instant || !tip._initialized) {
        tip.classList.add("no-anim");
        tip.style.transform = "translate3d(" + Math.round(left) + "px, " + Math.round(top) + "px, 0)";
        void tip.offsetWidth;
        tip.classList.remove("no-anim");
        tip._initialized = true;
      } else {
        tip.style.transform = "translate3d(" + Math.round(left) + "px, " + Math.round(top) + "px, 0)";
      }
    }

    function clearMonthHighlight() {
      highlightedRows.forEach(function (tr) { tr.classList.remove("is-highlighted"); });
      highlightedRows = [];
    }
    function highlightMonthRow(key) {
      clearMonthHighlight();
      if (!key) return;
      $all("tr[data-month-row]").forEach(function (tr) {
        if (tr.getAttribute("data-month-row") === key && isVisible(tr)) {
          tr.classList.add("is-highlighted");
          highlightedRows.push(tr);
        }
      });
    }

    // 缓存环形图中心默认文本，移开后恢复总额显示。
    $all("[data-donut]").forEach(function (root) {
      var svg = root.querySelector(".donut-svg");
      if (!svg) return;
      var cv = svg.querySelector(".donut-center-value");
      var cl = svg.querySelector(".donut-center-label");
      root._centerDefaults = {
        value: cv ? cv.textContent : "",
        label: cl ? cl.textContent : ""
      };
    });

    function clearCrosshair() {
      $all("svg.crosshair-on").forEach(function (svg) {
        svg.classList.remove("crosshair-on", "crosshair-empty");
      });
    }

    // 共享十字准星：只改 style.transform，由 CSS transition 插值滑行。
    function setLineCrosshair(el) {
      var svg = el ? el.closest("svg") : null;
      if (!svg || !svg.querySelector(".chart-crosshair")) { clearCrosshair(); return; }
      var bandTrack = svg.querySelector(".chart-band-track");
      var guideTrack = svg.querySelector(".chart-guide-track");
      var dotTrack = svg.querySelector(".chart-dot-track");
      var bandX = el.getAttribute("data-band-x");
      var ax = el.getAttribute("data-ax");
      var ay = el.getAttribute("data-ay");
      // 若参考线之前未显示，先瞬时放到目标列再淡入，避免从上一张图位置滑入。
      var wasOn = svg.classList.contains("crosshair-on");
      if (!wasOn) {
        [bandTrack, guideTrack, dotTrack].forEach(function (track) {
          if (track) track.style.transition = "none";
        });
      }
      if (bandTrack && bandX !== null) bandTrack.style.transform = "translate(" + bandX + "px, 0px)";
      if (guideTrack && ax !== null) guideTrack.style.transform = "translate(" + ax + "px, 0px)";
      if (dotTrack && ax !== null && ay !== null) dotTrack.style.transform = "translate(" + ax + "px, " + ay + "px)";
      if (!wasOn) {
        void svg.getBoundingClientRect();
        [bandTrack, guideTrack, dotTrack].forEach(function (track) {
          if (track) track.style.transition = "";
        });
      }
      svg.classList.toggle("crosshair-empty", el.getAttribute("data-has-value") === "0");
      svg.classList.add("crosshair-on");
    }

    // 环形图中心文本快速淡出换字再淡入（token 防快速切换竞态）。
    function swapCenterText(node, text) {
      if (!node || node.textContent === text) return;
      node._swapToken = (node._swapToken || 0) + 1;
      var token = node._swapToken;
      if (node._swapAnim) node._swapAnim.cancel();
      if (reduceMotion() || typeof node.animate !== "function") {
        node.textContent = text;
        return;
      }
      var out = node.animate([{ opacity: 1 }, { opacity: 0.12 }], { duration: 65, easing: "ease-in" });
      node._swapAnim = out;
      out.onfinish = function () {
        if (node._swapToken !== token) return;
        node.textContent = text;
        var inn = node.animate([{ opacity: 0.12 }, { opacity: 1 }], { duration: 150, easing: "ease-out" });
        node._swapAnim = inn;
      };
    }

    function clearDonut(root, instantCenter) {
      if (!root) return;
      $all("[data-donut-slice].is-active", root).forEach(function (el) { el.classList.remove("is-active"); });
      var svg = root.querySelector(".donut-svg");
      if (svg) {
        svg.classList.remove("has-active-slice");
        root._ringActive = false;
        var ring = svg.querySelector(".donut-active-ring");
        if (ring) ring.classList.remove("show");
        var cv = svg.querySelector(".donut-center-value");
        var cl = svg.querySelector(".donut-center-label");
        if (root._centerDefaults) {
          if (instantCenter) {
            if (cv && cv._swapAnim) cv._swapAnim.cancel();
            if (cl && cl._swapAnim) cl._swapAnim.cancel();
            if (cv) cv.textContent = root._centerDefaults.value;
            if (cl) cl.textContent = root._centerDefaults.label;
          } else {
            swapCenterText(cv, root._centerDefaults.value);
            swapCenterText(cl, root._centerDefaults.label);
          }
          if (cv) {
            cv.style.opacity = "";
            cv.classList.remove("is-long");
          }
        }
      }
    }

    function clearActive(instant) {
      if (activeEl) {
        activeEl.classList.remove("active");
        var donutRoot = activeEl.closest("[data-donut]");
        if (donutRoot) clearDonut(donutRoot, instant);
      }
      activeEl = null;
      lastTipEl = null;
      clearCrosshair();
      if (describedEl) {
        describedEl.removeAttribute("aria-describedby");
        describedEl = null;
      }
      if (tableHoverEl) {
        tableHoverEl.classList.remove("is-table-hover");
        tableHoverEl = null;
      }
      clearMonthHighlight();
      if (instant) tip.classList.add("no-anim");
      tip.classList.remove("show");
      if (instant) {
        void tip.offsetWidth;
        tip.classList.remove("no-anim");
      }
    }

    function activateDonut(el, ev) {
      var root = el.closest("[data-donut]");
      if (!root) return;
      var index = el.getAttribute("data-donut-slice");
      var svg = root.querySelector(".donut-svg");
      if (activeEl && activeEl !== el) activeEl.classList.remove("active");
      $all("[data-donut-slice]", root).forEach(function (node) {
        node.classList.toggle("is-active", node.getAttribute("data-donut-slice") === index);
      });
      if (svg) {
        svg.classList.add("has-active-slice");
        // 不搬动扇区 DOM；高亮环通过 inline style 改 dasharray/offset 触发 CSS 连续形变过渡。
        var srcCircle = svg.querySelector('[data-donut-slice="' + index + '"] circle');
        var ring = svg.querySelector(".donut-active-ring");
        if (srcCircle && ring) {
          // 刚进入环形图时直接落位淡入；在扇区之间连续移动时让弧长与角度平滑形变到新扇区。
          var freshEnter = !root._ringActive;
          if (freshEnter) ring.style.transition = "none";
          ring.style.strokeDasharray = srcCircle.getAttribute("stroke-dasharray") || "";
          ring.style.strokeDashoffset = srcCircle.getAttribute("stroke-dashoffset") || "";
          var prevClass = ring.getAttribute("data-color-class");
          if (prevClass) ring.classList.remove(prevClass);
          var colorClass = (srcCircle.getAttribute("class") || "").split(/\s+/)[0];
          if (colorClass) {
            ring.classList.add(colorClass);
            ring.setAttribute("data-color-class", colorClass);
          }
          if (freshEnter) {
            void ring.getBoundingClientRect();
            ring.style.transition = "";
          }
          root._ringActive = true;
          ring.classList.add("show");
        }
        var cv = svg.querySelector(".donut-center-value");
        var cl = svg.querySelector(".donut-center-label");
        var centerValue = el.getAttribute("data-center-value") || "";
        if (cv && centerValue) {
          swapCenterText(cv, centerValue);
          cv.classList.toggle("is-long", centerValue.length > 9);
        }
        if (cl) swapCenterText(cl, el.getAttribute("data-center-label") || "");
      }
      activeEl = el;
      el.classList.add("active");
    }

    function showFor(el, ev) {
      if (!el || !isVisible(el)) return;
      var wasOpen = tip.classList.contains("show");
      if (activeEl && activeEl !== el) {
        activeEl.classList.remove("active");
        var prevDonut = activeEl.closest("[data-donut]");
        if (prevDonut) clearDonut(prevDonut, false);
      }
      if (el.closest("[data-donut]")) {
        clearCrosshair();
        activateDonut(el, ev);
      } else {
        activeEl = el;
        el.classList.add("active");
        if (el.classList.contains("chart-slot")) setLineCrosshair(el);
        else clearCrosshair();
        highlightMonthRow(el.getAttribute("data-row-key"));
      }

      var data = el._tipData;
      if (!data) { tip.classList.remove("show"); lastTipEl = null; return; }
      renderTipData(data);
      tip.classList.add("show");
      positionTip(el, ev, false);

      // 内容微过渡：首次弹出用轻微上浮淡入，相邻点切换只做轻柔交叉淡入，气泡本体平滑滑行；
      // 同一元素重复触发（如悬停后再点按）不重复闪动。
      if (!wasOpen || lastTipEl !== el) {
        if (!wasOpen || tip._lastTargetOwner !== ownerRootOf(el)) {
          animateNode(tipInner, [
            { opacity: 0.2, transform: wasOpen ? "none" : "translateY(4px)" },
            { opacity: 1, transform: "none" }
          ], { duration: 170, easing: "cubic-bezier(0.22, 1, 0.36, 1)" });
        } else {
          animateNode(tipInner, [{ opacity: 0.45 }, { opacity: 1 }], { duration: 130, easing: "ease-out" });
        }
      }
      tip._lastTargetOwner = ownerRootOf(el);
      lastTipEl = el;
    }

    function ownerRootOf(el) {
      return el.closest("svg") || el.closest("[data-donut]") || el;
    }

    function pulseShiftTable() {
      $all("[data-shift-detail-panel] .table-scroll").forEach(function (wrap) {
        animateNode(wrap, [{ opacity: 0.4 }, { opacity: 1 }], { duration: 240, easing: "ease-out" });
      });
    }

    // 分桶筛选：严格按服务端下发的日期列表匹配班次明细行。
    function clearBandFilter() {
      if (selectedBandKey === null) return;
      selectedBandKey = null;
      $all("[data-band-select]").forEach(function (el) {
        el.classList.remove("is-selected");
        el.setAttribute("aria-pressed", "false");
      });
      $all("svg.is-band-filtering").forEach(function (svg) { svg.classList.remove("is-band-filtering"); });
      $all("[data-shift-detail-panel] tbody tr[data-shift-date]").forEach(function (tr) {
        tr.hidden = false;
      });
      $all("[data-band-filter-bar]").forEach(function (bar) { bar.hidden = true; });
      pulseShiftTable();
    }

    function toggleBandFilter(rowEl) {
      var key = rowEl.getAttribute("data-band-select");
      if (selectedBandKey === key) { clearBandFilter(); return; }

      var rawDates = rowEl.getAttribute("data-dates") || "";
      var dates = rawDates ? rawDates.split(",") : [];
      var dateMap = Object.create(null);
      dates.forEach(function (d) { dateMap[d] = true; });

      selectedBandKey = key;
      $all("[data-band-select]").forEach(function (el) {
        var on = el === rowEl;
        el.classList.toggle("is-selected", on);
        el.setAttribute("aria-pressed", on ? "true" : "false");
      });
      var svg = rowEl.closest("svg");
      if (svg) svg.classList.add("is-band-filtering");
      $all("[data-shift-detail-panel] tbody tr[data-shift-date]").forEach(function (tr) {
        tr.hidden = !dateMap[tr.getAttribute("data-shift-date")];
      });

      $all("[data-band-filter-bar]").forEach(function (bar) { bar.hidden = false; });
      $all("[data-band-filter-text]").forEach(function (node) {
        node.textContent = fmt("chart.band_filter_active", { label: rowEl.getAttribute("data-band-label") || "", n: dates.length });
      });
      pulseShiftTable();

      // 班次明细表在分桶图上方：选中后平滑滚动过去让筛选结果立即可见。
      var panel = $("[data-shift-detail-panel]");
      if (panel && panel.scrollIntoView) {
        panel.scrollIntoView({ behavior: reduceMotion() ? "auto" : "smooth", block: "start" });
      }
    }

    // 指标切换免刷新：切换 hidden 后给新面板一个快速上浮淡入过渡（取消旧动画防快速连点叠加）。
    function activateMetricPanel(section, key, pushUrl) {
      if (!section || !key) return false;
      var panelsWrap = section.querySelector("[data-metric-panels]");
      if (!panelsWrap) return false;
      var prevPanel = null;
      Array.prototype.forEach.call(panelsWrap.children, function (panel) {
        if (!panel.hidden) prevPanel = panel;
      });
      var prevKey = prevPanel ? prevPanel.getAttribute("data-metric-panel") : null;
      var targetPanel = null;
      Array.prototype.forEach.call(panelsWrap.children, function (panel) {
        var match = panel.getAttribute("data-metric-panel") === key;
        panel.hidden = !match;
        if (match) targetPanel = panel;
        if (panel._enterAnim) { panel._enterAnim.cancel(); panel._enterAnim = null; }
      });
      if (!targetPanel) return false;

      $all("a[data-metric-link]", section).forEach(function (link) {
        link.classList.toggle("active", link.getAttribute("data-metric-link") === key);
      });
      clearActive(true);

      if (prevKey !== key) {
        targetPanel._enterAnim = animateNode(
          targetPanel,
          [{ opacity: 0, transform: "translateY(10px)" }, { opacity: 1, transform: "translateY(0px)" }],
          { duration: 280, easing: "cubic-bezier(0.16, 1, 0.3, 1)" }
        );
      }

      if (pushUrl !== false && window.history && window.history.pushState) {
        try {
          var url = new URL(window.location.href);
          url.searchParams.set("metric", key);
          window.history.pushState({ metric: key }, "", url.pathname + url.search + url.hash);
        } catch (err) { /* 隐私模式等限制 history 时保留内存切换 */ }
      }
      return true;
    }

    // 事件委托：悬停、触屏点按预览、键盘聚焦、方向键漫游、Esc 关闭。
    function chartItemFromEvent(e) {
      var target = e.target;
      if (!target || !target.closest) return null;
      return target.closest("[data-chart-item], [data-donut-slice]");
    }

    document.addEventListener("pointermove", function (e) {
      var item = chartItemFromEvent(e);
      if (!item || !isVisible(item)) {
        if (activeEl && document.activeElement !== activeEl && !(document.activeElement && document.activeElement.closest("[data-donut-slice]") === activeEl)) {
          clearActive();
        }
        return;
      }
      if (item === activeEl && !item.closest("[data-donut]")) return;
      showFor(item, e);
    });

    document.addEventListener("pointerdown", function (e) {
      var target = e.target;
      var item = target && target.closest ? target.closest("[data-chart-item], [data-donut-slice]") : null;
      if (item && isVisible(item)) {
        // 触屏点按立即给视觉/提示反馈；不阻止默认行为，保证 <a> 单击直接跳转。
        showFor(item, e);
        return;
      }
      if (target && target.closest && target.closest("[data-band-filter-bar]")) return;
      clearActive();
    });

    document.addEventListener("focusin", function (e) {
      var target = e.target;
      if (!target || !target.closest) return;
      // 图例链接在 <li data-tip> 内：向上找到承载 tooltip 的图例行。
      var holder = target.closest("[data-tip], [data-donut-slice], [data-chart-item]");
      if (!holder || !isVisible(holder)) { clearActive(); return; }
      showFor(holder, e);
      if (describedEl && describedEl !== target) describedEl.removeAttribute("aria-describedby");
      describedEl = target;
      target.setAttribute("aria-describedby", tip.id);
    });

    document.addEventListener("focusout", function () {
      setTimeout(function () {
        var current = document.activeElement;
        if (!current || !current.closest || !current.closest("[data-tip], [data-donut-slice], [data-chart-item]")) {
          clearActive();
        }
      }, 0);
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        clearActive();
        clearBandFilter();
        return;
      }
      var current = document.activeElement;
      if (!current || !current.closest) return;

      // 分桶按钮语义：<g role="button"> 无原生键盘激活行为，手动响应 Enter 与 Space。
      if (current.hasAttribute("data-band-select") && (e.key === "Enter" || e.key === " " || e.key === "Spacebar")) {
        e.preventDefault();
        lastBandKeyToggleAt = Date.now();
        toggleBandFilter(current);
        return;
      }

      var step = 0;
      if (e.key === "ArrowRight" || e.key === "ArrowDown") step = 1;
      else if (e.key === "ArrowLeft" || e.key === "ArrowUp") step = -1;
      if (!step) return;

      var scope = current.closest("svg") || current.closest(".donut-legend");
      if (!scope) return;
      var selector = scope.matches("svg.donut-svg") ? "[data-donut-slice]" : (scope.classList.contains("donut-legend") ? "a.legend-link" : "[data-chart-item]");
      var candidates = $all(selector, scope).filter(function (el) {
        if (!isVisible(el)) return false;
        if (scope.classList.contains("donut-legend")) return true;
        return el.tagName.toLowerCase() === "a" || el.hasAttribute("tabindex");
      });
      if (!candidates.length) return;
      var idx = -1;
      candidates.forEach(function (el, i) { if (el === current || el.contains(current)) idx = i; });
      if (idx < 0) return;
      e.preventDefault();
      var nextEl = candidates[(idx + step + candidates.length) % candidates.length];
      if (nextEl && nextEl.focus) nextEl.focus();
    });

    // 点击：指标链接拦截走免刷新切换；分桶行切换筛选；其余 <a> 全部交给浏览器原生跳转。
    document.addEventListener("click", function (e) {
      var target = e.target;
      if (!target || !target.closest) return;

      var metricLink = target.closest("a[data-metric-link]");
      if (metricLink && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
        var section = metricLink.closest("[data-metric-section]");
        if (section && activateMetricPanel(section, metricLink.getAttribute("data-metric-link"), true)) {
          e.preventDefault();
        }
        return;
      }

      if (target.closest("[data-band-clear]")) {
        clearBandFilter();
        return;
      }
      if (target.closest("[data-band-locate]")) {
        var panel = $("[data-shift-detail-panel]");
        if (panel && panel.scrollIntoView) {
          panel.scrollIntoView({ behavior: reduceMotion() ? "auto" : "smooth", block: "start" });
        }
        return;
      }

      // 分桶行点击筛选：键盘触发已在 keydown 处理，此处跳过其紧随的合成 click 防重复切换。
      var bandRow = target.closest("[data-band-select]");
      if (bandRow) {
        if (Date.now() - lastBandKeyToggleAt < 300) return;
        toggleBandFilter(bandRow);
      }
    });

    // 表格行反向高亮图表对应月份柱/槽位（独立类名，不与提示层 active 状态互相覆盖）。
    document.addEventListener("pointerover", function (e) {
      var tr = e.target && e.target.closest ? e.target.closest("tr[data-month-row]") : null;
      if (!tr) return;
      if (tableHoverEl) tableHoverEl.classList.remove("is-table-hover");
      tableHoverEl = null;
      var key = tr.getAttribute("data-month-row");
      $all("[data-row-key]").forEach(function (el) {
        if (isVisible(el) && el.getAttribute("data-row-key") === key) {
          el.classList.add("is-table-hover");
          tableHoverEl = el;
        }
      });
    });
    document.addEventListener("pointerout", function (e) {
      var tr = e.target && e.target.closest ? e.target.closest("tr[data-month-row]") : null;
      if (!tr) return;
      if (e.relatedTarget && tr.contains(e.relatedTarget)) return;
      if (tableHoverEl) {
        tableHoverEl.classList.remove("is-table-hover");
        tableHoverEl = null;
      }
    });

    window.addEventListener("popstate", function () {
      var section = $("[data-metric-section]");
      if (!section) return;
      try {
        var key = new URL(window.location.href).searchParams.get("metric");
        if (!key) {
          var first = section.querySelector("a[data-metric-link]");
          key = first ? first.getAttribute("data-metric-link") : "";
        }
        if (key) activateMetricPanel(section, key, false);
      } catch (err) { /* 忽略非法 history 状态 */ }
    });

    document.addEventListener("scroll", function (e) {
      // 键盘聚焦触发 .chart-scroll 内部横向滚动时提示紧贴锚点跟随（不延迟甩尾）；
      // 仅当锚点滚出该滚动容器可视范围或页面本身滚动时才隐藏。
      var target = e.target;
      if (activeEl && target && target.nodeType === 1 && target.contains(activeEl)) {
        var pt = anchorPoint(activeEl, null);
        var box = target.getBoundingClientRect();
        if (pt.x >= box.left - 8 && pt.x <= box.right + 8) {
          positionTip(activeEl, null, true);
          return;
        }
      }
      clearActive(true);
    }, true);
    window.addEventListener("resize", function () { clearActive(true); });
    document.addEventListener("pointerleave", function () { clearActive(false); });
  }

  /* ---------- 自定义日期 / 月份 / 时间选择面板 ---------- */
  function initPickers() {
    var panel = document.createElement("div");
    panel.className = "picker-panel";
    panel.hidden = true;
    panel.setAttribute("role", "dialog");
    document.body.appendChild(panel);
    var activeInput = null;
    var state = null;

    function txt(key, fallback) { return T[key] || fallback; }
    function pad2(n) { return (n < 10 ? "0" : "") + n; }
    function todayParts() {
      var d = new Date();
      return { y: d.getFullYear(), m: d.getMonth() + 1, d: d.getDate() };
    }
    function parseDate(v) {
      var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(v || "");
      return m ? { y: parseInt(m[1], 10), m: parseInt(m[2], 10), d: parseInt(m[3], 10) } : null;
    }
    function parseMonth(v) {
      var m = /^(\d{4})-(\d{2})/.exec(v || "");
      return m ? { y: parseInt(m[1], 10), m: parseInt(m[2], 10) } : null;
    }
    function parseTime(v) {
      var m = /^(\d{1,2}):(\d{2})/.exec(v || "");
      return m ? { h: parseInt(m[1], 10), mi: parseInt(m[2], 10) } : null;
    }
    function modeOf(input) {
      if (input.type === "month") return "month";
      if (input.type === "time") return "time";
      return "date";
    }
    function emit(input) {
      input.dispatchEvent(new Event("input", { bubbles: true }));
      input.dispatchEvent(new Event("change", { bubbles: true }));
    }
    function el(tag, cls, text) {
      var node = document.createElement(tag);
      if (cls) node.className = cls;
      if (text !== undefined && text !== null) node.textContent = text;
      return node;
    }
    function button(cls, text) {
      var b = el("button", cls, text);
      b.type = "button";
      return b;
    }
    function position() {
      if (!activeInput || panel.hidden) return;
      var rect = activeInput.getBoundingClientRect();
      var pw = panel.offsetWidth;
      var ph = panel.offsetHeight;
      var left = rect.left;
      if (left + pw > window.innerWidth - 8) left = window.innerWidth - pw - 8;
      if (left < 8) left = 8;
      var top = rect.bottom + 6;
      if (top + ph > window.innerHeight - 8 && rect.top - ph - 6 >= 8) top = rect.top - ph - 6;
      if (top < 8) top = 8;
      panel.style.left = Math.round(left) + "px";
      panel.style.top = Math.round(top) + "px";
    }
    function close() {
      if (!panel.hidden) {
        panel.hidden = true;
        panel.innerHTML = "";
      }
      if (activeInput) activeInput.removeAttribute("aria-expanded");
      activeInput = null;
      state = null;
    }
    function applyValue(value) {
      if (!activeInput) return;
      var input = activeInput;
      input.value = value;
      emit(input);
      close();
    }
    function buildHead(onPrev, onNext, prevLabel, nextLabel, titleNodes) {
      var head = el("div", "picker-head");
      var prev = button("picker-nav", "‹");
      prev.setAttribute("aria-label", prevLabel);
      prev.addEventListener("click", onPrev);
      var next = button("picker-nav", "›");
      next.setAttribute("aria-label", nextLabel);
      next.addEventListener("click", onNext);
      var title = el("div", "picker-head-title");
      titleNodes.forEach(function (node) { title.appendChild(node); });
      head.appendChild(prev);
      head.appendChild(title);
      head.appendChild(next);
      return head;
    }
    function yearSelect(year, onChange) {
      var select = el("select");
      select.setAttribute("aria-label", txt("picker.header_year", "{y}年").replace("{y}", ""));
      var base = new Date().getFullYear();
      var startY = Math.min(base - 20, year - 5);
      var endY = Math.max(base + 10, year + 5);
      for (var y = startY; y <= endY; y++) {
        var opt = el("option", null, txt("picker.header_year", "{y}年").replace("{y}", y));
        opt.value = String(y);
        if (y === year) opt.selected = true;
        select.appendChild(opt);
      }
      select.addEventListener("change", function () { onChange(parseInt(select.value, 10)); });
      return select;
    }
    function monthSelect(month, onChange) {
      var select = el("select");
      select.setAttribute("aria-label", txt("picker.header_month", "选择月份"));
      for (var m = 1; m <= 12; m++) {
        var opt = el("option", null, txt("picker.month_fmt", "{m}月").replace("{m}", m));
        opt.value = String(m);
        if (m === month) opt.selected = true;
        select.appendChild(opt);
      }
      select.addEventListener("change", function () { onChange(parseInt(select.value, 10)); });
      return select;
    }
    function buildFoot(leftNodes, rightNodes) {
      var foot = el("div", "picker-foot");
      var left = el("div", "picker-foot-group");
      var right = el("div", "picker-foot-group");
      leftNodes.forEach(function (n) { left.appendChild(n); });
      rightNodes.forEach(function (n) { right.appendChild(n); });
      foot.appendChild(left);
      foot.appendChild(right);
      return foot;
    }
    function linkButton(text, cls, onClick) {
      var b = button("picker-link" + (cls ? " " + cls : ""), text);
      b.addEventListener("click", onClick);
      return b;
    }

    function shiftMonth(delta) {
      var total = state.viewY * 12 + (state.viewM - 1) + delta;
      state.viewY = Math.floor(total / 12);
      state.viewM = total - state.viewY * 12 + 1;
      renderDate();
    }
    function renderDate() {
      panel.innerHTML = "";
      var ySel = yearSelect(state.viewY, function (y) { state.viewY = y; renderDate(); });
      var mSel = monthSelect(state.viewM, function (m) { state.viewM = m; renderDate(); });
      panel.appendChild(buildHead(
        function () { shiftMonth(-1); },
        function () { shiftMonth(1); },
        txt("picker.prev_month", "上个月"),
        txt("picker.next_month", "下个月"),
        [ySel, mSel]
      ));
      var weekdays = el("div", "picker-weekdays");
      txt("picker.weekdays", "一,二,三,四,五,六,日").split(",").forEach(function (w) {
        weekdays.appendChild(el("span", null, w.trim()));
      });
      panel.appendChild(weekdays);
      var grid = el("div", "picker-days");
      var today = todayParts();
      var sel = state.selected;
      var first = new Date(state.viewY, state.viewM - 1, 1);
      var offset = (first.getDay() + 6) % 7;
      for (var i = 0; i < 42; i++) {
        var cur = new Date(state.viewY, state.viewM - 1, 1 - offset + i);
        var y = cur.getFullYear();
        var m = cur.getMonth() + 1;
        var d = cur.getDate();
        var iso = y + "-" + pad2(m) + "-" + pad2(d);
        var cls = "picker-day";
        if (y !== state.viewY || m !== state.viewM) cls += " other";
        if (y === today.y && m === today.m && d === today.d) cls += " today";
        if (sel && y === sel.y && m === sel.m && d === sel.d) cls += " selected";
        var dayBtn = button(cls, String(d));
        dayBtn.setAttribute("data-date", iso);
        dayBtn.setAttribute("aria-label", iso);
        dayBtn.addEventListener("click", function () {
          applyValue(this.getAttribute("data-date"));
        });
        grid.appendChild(dayBtn);
      }
      panel.appendChild(grid);
      var now = todayParts();
      panel.appendChild(buildFoot(
        [linkButton(txt("picker.today", "今天"), "", function () {
          applyValue(now.y + "-" + pad2(now.m) + "-" + pad2(now.d));
        })],
        [linkButton(txt("picker.clear", "清除"), "muted", function () { applyValue(""); })]
      ));
      position();
    }
    function renderMonth() {
      panel.innerHTML = "";
      var ySel = yearSelect(state.viewY, function (y) { state.viewY = y; renderMonth(); });
      panel.appendChild(buildHead(
        function () { state.viewY -= 1; renderMonth(); },
        function () { state.viewY += 1; renderMonth(); },
        txt("picker.prev_year", "上一年"),
        txt("picker.next_year", "下一年"),
        [ySel]
      ));
      var grid = el("div", "picker-months");
      var today = todayParts();
      for (var m = 1; m <= 12; m++) {
        var cls = "picker-month";
        if (state.selected && state.selected.y === state.viewY && state.selected.m === m) cls += " selected";
        if (today.y === state.viewY && today.m === m) cls += " today";
        var mBtn = button(cls, txt("picker.month_fmt", "{m}月").replace("{m}", m));
        (function (month) {
          mBtn.addEventListener("click", function () {
            applyValue(state.viewY + "-" + pad2(month));
          });
        })(m);
        grid.appendChild(mBtn);
      }
      panel.appendChild(grid);
      var now = todayParts();
      panel.appendChild(buildFoot(
        [linkButton(txt("picker.this_month", "本月"), "", function () {
          applyValue(now.y + "-" + pad2(now.m));
        })],
        [linkButton(txt("picker.clear", "清除"), "muted", function () { applyValue(""); })]
      ));
      position();
    }
    var timeValueEl = null;
    var hourButtons = [];
    var minuteButtons = [];
    function syncTime() {
      if (!state) return;
      if (timeValueEl) timeValueEl.textContent = pad2(state.pendingH) + ":" + pad2(state.pendingMi);
      hourButtons.forEach(function (b, idx) { b.classList.toggle("selected", idx === state.pendingH); });
      minuteButtons.forEach(function (b, idx) { b.classList.toggle("selected", idx === state.pendingMi); });
    }
    function buildTimeList(unit, count, getValue, onPick) {
      var col = el("div", "picker-time-col");
      col.appendChild(el("span", null, txt(unit === "hour" ? "picker.hour" : "picker.minute", unit === "hour" ? "时" : "分")));
      var list = el("div", "picker-time-list");
      list.setAttribute("data-unit", unit);
      var buttons = [];
      for (var i = 0; i < count; i++) {
        var item = button("picker-time-item", pad2(i));
        item.setAttribute("aria-label", pad2(i));
        item.addEventListener("click", (function (val) { return function () { onPick(val); }; })(i));
        list.appendChild(item);
        buttons.push(item);
      }
      col.appendChild(list);
      return { col: col, list: list, buttons: buttons };
    }
    function renderTime() {
      panel.innerHTML = "";
      timeValueEl = el("span", "picker-time-value", pad2(state.pendingH) + ":" + pad2(state.pendingMi));
      var head = el("div", "picker-head");
      var title = el("div", "picker-head-title", txt("picker.header_time", "选择时间"));
      head.appendChild(title);
      head.appendChild(timeValueEl);
      panel.appendChild(head);
      var cols = el("div", "picker-time-cols");
      var hours = buildTimeList("hour", 24, null, function (val) { state.pendingH = val; syncTime(); });
      var minutes = buildTimeList("minute", 60, null, function (val) { state.pendingMi = val; syncTime(); });
      hourButtons = hours.buttons;
      minuteButtons = minutes.buttons;
      cols.appendChild(hours.col);
      cols.appendChild(minutes.col);
      panel.appendChild(cols);
      panel.appendChild(buildFoot(
        [
          linkButton(txt("picker.now", "现在"), "", function () {
            var d = new Date();
            applyValue(pad2(d.getHours()) + ":" + pad2(d.getMinutes()));
          }),
          linkButton(txt("picker.clear", "清除"), "muted", function () { applyValue(""); })
        ],
        [
          linkButton(txt("picker.confirm", "确定"), "confirm", function () {
            applyValue(pad2(state.pendingH) + ":" + pad2(state.pendingMi));
          })
        ]
      ));
      syncTime();
      // 打开时把选中项滚动到列中间，避免长时间列表看不到当前值
      function center(list, index) {
        var item = list.children[index];
        if (item) list.scrollTop = Math.max(0, item.offsetTop - list.clientHeight / 2 + item.offsetHeight / 2);
      }
      center(hours.list, state.pendingH);
      center(minutes.list, state.pendingMi);
      position();
    }

    function open(input) {
      if (!input || input.disabled) return;
      if (activeInput === input && !panel.hidden) { close(); return; }
      if (activeInput) activeInput.removeAttribute("aria-expanded");
      activeInput = input;
      input.setAttribute("aria-expanded", "true");
      var mode = modeOf(input);
      panel.className = "picker-panel" + (mode === "time" ? " picker-time" : "");
      panel.hidden = false;
      panel.innerHTML = "";
      if (mode === "date") {
        var sel = parseDate(input.value) || todayParts();
        state = { mode: "date", viewY: sel.y, viewM: sel.m, selected: parseDate(input.value) };
        renderDate();
      } else if (mode === "month") {
        var selM = parseMonth(input.value) || todayParts();
        state = { mode: "month", viewY: selM.y, selected: parseMonth(input.value) };
        renderMonth();
      } else {
        var now = new Date();
        var t = parseTime(input.value) || { h: now.getHours(), mi: now.getMinutes() };
        state = { mode: "time", pendingH: t.h, pendingMi: t.mi };
        renderTime();
      }
      position();
    }

    var pickerSelector = 'input[type="date"], input[type="month"], input[type="time"]';
    // 记录物理按压目标：区分真实点击输入框与 label 文字转发的合成点击。
    var pressedInput = null;
    document.addEventListener("click", function (e) {
      var input = e.target && e.target.closest ? e.target.closest(pickerSelector) : null;
      if (!input) return;
      e.preventDefault();
      // label 文字转发的合成点击只聚焦、不展开：面板打开时点击标签文字应保持折叠。
      if (pressedInput !== input) {
        try { input.focus({ preventScroll: true }); } catch (err) { input.focus(); }
        return;
      }
      open(input);
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !panel.hidden) { close(); return; }
      var input = e.target && e.target.closest ? e.target.closest(pickerSelector) : null;
      if (!input) return;
      if (e.key === "Enter" || e.key === " " || e.key === "ArrowDown" || e.key === "F4" || (e.altKey && e.key === "ArrowDown")) {
        e.preventDefault();
        open(input);
      }
    });
    document.addEventListener("pointerdown", function (e) {
      pressedInput = e.target && e.target.closest ? e.target.closest(pickerSelector) : null;
      if (panel.hidden) return;
      if (e.target && e.target.closest && e.target.closest(".select-panel")) return;
      if (panel.contains(e.target)) return;
      if (activeInput && e.target === activeInput) return;
      close();
    });
    window.addEventListener("resize", close);
    window.addEventListener("scroll", function (e) {
      if (panel.hidden) return;
      var target = e.target;
      if (target && target.nodeType === 1 && panel.contains(target)) return;
      position();
    }, true);
  }

  /* ---------- 自定义下拉选择面板（替换原生 select 弹层） ---------- */
  function initSelects() {
    var panel = document.createElement("div");
    panel.className = "select-panel";
    panel.id = "custom-select-panel";
    panel.hidden = true;
    panel.setAttribute("role", "listbox");
    document.body.appendChild(panel);

    var activeSelect = null;
    var optionEls = [];
    var activeIndex = -1;
    var typeBuffer = "";
    var typeTime = 0;

    function optionsOf(select) {
      var result = [];
      for (var i = 0; i < select.options.length; i++) {
        var opt = select.options[i];
        result.push(opt);
      }
      return result;
    }
    function enabledIndex(from, step) {
      var idx = from;
      while (idx >= 0 && idx < optionEls.length) {
        if (!optionEls[idx].classList.contains("disabled")) return idx;
        idx += step;
      }
      return -1;
    }
    function setActive(idx, scroll) {
      if (idx < 0 || idx >= optionEls.length) return;
      activeIndex = idx;
      optionEls.forEach(function (el, i) { el.classList.toggle("active", i === idx); });
      if (activeSelect) activeSelect.setAttribute("aria-activedescendant", optionEls[idx].id);
      if (scroll && optionEls[idx].scrollIntoView) {
        optionEls[idx].scrollIntoView({ block: "nearest" });
      }
    }
    function close() {
      if (!panel.hidden) {
        panel.hidden = true;
        panel.innerHTML = "";
      }
      if (activeSelect) {
        activeSelect.removeAttribute("aria-expanded");
        activeSelect.removeAttribute("aria-activedescendant");
      }
      activeSelect = null;
      optionEls = [];
      activeIndex = -1;
    }
    function position() {
      if (!activeSelect || panel.hidden) return;
      if (!document.body.contains(activeSelect)) { close(); return; }
      var rect = activeSelect.getBoundingClientRect();
      var pw = panel.offsetWidth;
      var ph = panel.offsetHeight;
      var left = rect.left;
      if (left + pw > window.innerWidth - 8) left = window.innerWidth - pw - 8;
      if (left < 8) left = 8;
      var top = rect.bottom + 6;
      if (top + ph > window.innerHeight - 8 && rect.top - ph - 6 >= 8) top = rect.top - ph - 6;
      if (top < 8) top = 8;
      panel.style.left = Math.round(left) + "px";
      panel.style.top = Math.round(top) + "px";
    }
    function open(select, preferDir) {
      if (!select || select.disabled || select.multiple || (select.size && select.size > 1)) return;
      if (activeSelect === select && !panel.hidden) { close(); return; }
      close();
      activeSelect = select;
      select.setAttribute("aria-expanded", "true");
      optionEls = [];
      panel.innerHTML = "";
      var all = optionsOf(select);
      var selectedIdx = -1;
      for (var i = 0; i < all.length; i++) {
        var opt = all[i];
        var item = document.createElement("div");
        item.className = "select-option" + (opt.disabled ? " disabled" : "") +
          (opt.selected ? " selected" : "");
        item.id = "custom-select-option-" + i;
        item.setAttribute("role", "option");
        item.setAttribute("aria-selected", opt.selected ? "true" : "false");
        if (opt.disabled) item.setAttribute("aria-disabled", "true");
        var label = document.createElement("span");
        label.className = "select-option-label";
        label.textContent = opt.textContent.replace(/\s+/g, " ").trim();
        item.appendChild(label);
        item.setAttribute("data-index", String(i));
        panel.appendChild(item);
        optionEls.push(item);
        if (opt.selected) selectedIdx = i;
      }
      if (!optionEls.length) return;
      panel.style.minWidth = Math.max(120, Math.round(select.getBoundingClientRect().width)) + "px";
      panel.hidden = false;
      var start = selectedIdx;
      if (start < 0 || optionEls[start].classList.contains("disabled")) {
        start = enabledIndex(0, 1);
      }
      if (preferDir === "last") start = enabledIndex(optionEls.length - 1, -1);
      if (start >= 0) setActive(start, true);
      position();
      try { select.focus({ preventScroll: true }); } catch (e) { select.focus(); }
    }
    function choose(idx) {
      var select = activeSelect;
      if (!select || idx < 0 || idx >= optionEls.length) return;
      var item = optionEls[idx];
      if (item.classList.contains("disabled")) return;
      var opt = select.options[parseInt(item.getAttribute("data-index"), 10)];
      if (!opt) return;
      var changed = select.value !== opt.value;
      close();
      if (changed) {
        select.value = opt.value;
        select.dispatchEvent(new Event("input", { bubbles: true }));
        select.dispatchEvent(new Event("change", { bubbles: true }));
      }
      try { select.focus({ preventScroll: true }); } catch (e) { select.focus(); }
    }
    function optionFromTarget(target) {
      return target && target.closest ? target.closest(".select-option") : null;
    }
    function typingJump(key) {
      var now = Date.now();
      if (now - typeTime > 600) typeBuffer = "";
      typeTime = now;
      typeBuffer += key.toLowerCase();
      for (var step = 1; step <= optionEls.length; step++) {
        var idx = (Math.max(activeIndex, 0) + step) % optionEls.length;
        if (optionEls[idx].classList.contains("disabled")) continue;
        var label = optionEls[idx].querySelector(".select-option-label").textContent.toLowerCase();
        if (label.indexOf(typeBuffer) === 0) { setActive(idx, true); return; }
      }
    }

    // 鼠标/触控：拦截原生弹层并打开统一风格面板。
    // 开合只由 pointerdown 决定；click 仅负责拦截原生弹层与标签转发，
    // 否则「pointerdown 关闭 + label 转发的合成 click 重新打开」会让面板无法收起。
    var pressedSelect = null;
    document.addEventListener("pointerdown", function (e) {
      var target = e.target;
      if (!target || !target.closest) return;
      pressedSelect = target.closest("select") || null;
      if (panel.contains(target)) {
        var item = optionFromTarget(target);
        e.preventDefault();
        e.stopPropagation();
        if (item) choose(parseInt(item.getAttribute("data-index"), 10));
        return;
      }
      var select = target.closest("select");
      if (select) {
        if (select.disabled) return;
        e.preventDefault();
        if (activeSelect === select && !panel.hidden) { close(); return; }
        open(select);
        return;
      }
      if (!panel.hidden) close();
    }, true);

    // 键盘：保留原生 select 的表单语义与焦点，面板选项由本脚本驱动。
    document.addEventListener("click", function (e) {
      var select = e.target && e.target.closest ? e.target.closest("select") : null;
      if (!select || select.disabled) return;
      e.preventDefault();
      // label 文字转发的合成点击（物理按压不在 select 上）只聚焦、不展开：
      // 面板打开时点击标签文字应保持折叠而不是重新展开。
      if (pressedSelect !== select) {
        try { select.focus({ preventScroll: true }); } catch (err) { select.focus(); }
        return;
      }
      pressedSelect = null; // 开合已在 pointerdown 中处理
    }, true);

    document.addEventListener("keydown", function (e) {
      var select = e.target && e.target.closest ? e.target.closest("select") : null;
      if (!select || select.disabled) return;
      var isOpen = activeSelect === select && !panel.hidden;
      var key = e.key;
      if (!isOpen) {
        if (key === "Enter" || key === " " || key === "ArrowDown" || key === "ArrowUp" ||
            key === "F4" || (e.altKey && key === "ArrowDown")) {
          e.preventDefault();
          open(select, key === "ArrowUp" ? "last" : "");
        }
        return;
      }
      if (key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        close();
        return;
      }
      if (key === "Tab") { close(); return; }
      if (key === "ArrowDown" || key === "ArrowUp") {
        e.preventDefault();
        var step = key === "ArrowDown" ? 1 : -1;
        var next = enabledIndex(activeIndex + step, step);
        if (next >= 0) setActive(next, true);
      } else if (key === "Home") {
        e.preventDefault();
        var first = enabledIndex(0, 1);
        if (first >= 0) setActive(first, true);
      } else if (key === "End") {
        e.preventDefault();
        var last = enabledIndex(optionEls.length - 1, -1);
        if (last >= 0) setActive(last, true);
      } else if (key === "Enter" || key === " ") {
        e.preventDefault();
        if (activeIndex >= 0) choose(activeIndex);
      } else if (key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
        typingJump(key);
      }
    }, true);

    window.addEventListener("resize", function () {
      if (!panel.hidden) position();
    });
    window.addEventListener("scroll", function (e) {
      if (panel.hidden) return;
      var target = e.target;
      if (target && target.nodeType === 1 && panel.contains(target)) return;
      position();
    }, true);
  }

  /* ---------- 启动 ---------- */
  document.addEventListener("DOMContentLoaded", function () {
    initTheme();
    bindDrawerControls();
    bindGenericActions();
    bindAutoSubmit();
    initChartTooltips();
    initPickers();
    initSelects();
    initPasswordModal();
    var page = document.body.getAttribute("data-page");
    if (page === "login") initLogin();
    if (page === "setup") initSetup();
    if (page === "platforms") initPlatforms();
    if (page === "shifts") initShifts();
    if (page === "orders") initOrders();
    if (page === "expenses") initExpenses();
    if (page === "cards") initCards();
    if (page === "trash") initTrash();
    if (page === "audit") initAudit();
    if (page === "backup") initBackup();
    if (page === "accounts") initAccounts();
    if (page === "settings") initSettings();
    if (page === "upgrade") initUpgradePage();
  });
})();
