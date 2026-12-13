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
    // 修改密码 + 退出登录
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
        if (!window.confirm(msg)) return;
        api("DELETE", "/api/v1/platforms/" + item.id + "?confirm=true")
          .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
        if (!window.confirm(msg)) return;
        api("DELETE", "/api/v1/shifts/" + encodeURIComponent(item.work_date) + "?confirm=true")
          .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
        if (!window.confirm(T["js.delete_confirm"] || "confirm delete?")) return;
        var item = JSON.parse(btn.getAttribute("data-payload"));
        api("DELETE", "/api/v1/orders/" + item.id + "?confirm=true")
          .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
        if (!window.confirm(msg)) return;
        api("DELETE", opts.apiBase + "/" + item.id + "?confirm=true")
          .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
        if (!window.confirm(T["js.delete_confirm"] || "confirm delete?")) return;
        var item = JSON.parse(btn.getAttribute("data-payload"));
        api("DELETE", "/api/v1/expenses/" + item.id + "?confirm=true")
          .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
        if (!window.confirm(msg)) return;
        api("DELETE", "/api/v1/cards/" + item.id + "?confirm=true")
          .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
        if (!window.confirm(T["trash.purge_warn"] || "purge?")) return;
        var url = "/api/v1/trash/" + btn.getAttribute("data-entity") + "/" + btn.getAttribute("data-id") + "?confirm=true";
        api("DELETE", url)
          .then(function () { toast(T["js.purged"] || "purged", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
        $("#audit-detail-title").textContent = item.action + " · " + item.entity_label;
        $("#audit-detail-before").textContent = item.before ? JSON.stringify(item.before, null, 2) : none;
        $("#audit-detail-after").textContent = item.after ? JSON.stringify(item.after, null, 2) : none;
        openDrawer("audit-drawer");
      });
    });
  }

  /* ---------- 页面：备份 ---------- */
  function initBackup() {
    var form = $("#backup-import-form");
    if (!form) return;
    var checkbox = $("#backup-import-confirm");
    var button = $("#backup-import-btn");
    var fileInput = $("#backup-import-file");
    if (checkbox && button) {
      checkbox.addEventListener("change", function () { button.disabled = !checkbox.checked; });
    }
    form.addEventListener("submit", function (e) {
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
  }

  /* ---------- 页面：账户 ---------- */
  function initAccounts() {
    var tokenForm = $("#token-form");
    if (!tokenForm) return;

    var tokenModal = $("#token-modal");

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
        api("POST", "/api/v1/tokens/" + item.id + "/revoke")
          .then(function () { toast(T["js.revoked"] || "revoked", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });
    $all('[data-action="delete-token"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        var msg = (T["accounts.token_delete_warn"] || "confirm delete?").replace("{name}", item.name);
        if (!window.confirm(msg)) return;
        api("DELETE", "/api/v1/tokens/" + item.id + "?confirm=true")
          .then(function () { toast(T["js.deleted"] || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });
    var logoutOthers = $('[data-action="logout-others"]');
    if (logoutOthers) {
      logoutOthers.addEventListener("click", function () {
        api("POST", "/api/v1/auth/logout-others")
          .then(function () { toast(T["js.sessions_offline"] || "done", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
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
    if (checkBtn && out) {
      checkBtn.addEventListener("click", function () {
        checkBtn.disabled = true;
        api("GET", "/api/v1/system/update-check").then(function (data) {
          if (!data.checked) {
            out.textContent = T["update.disabled"] || "update check disabled";
          } else if (data.update_available) {
            // 发现新版本：事实（有新版本 + 链接）放主位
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

  /* ---------- 启动 ---------- */
  document.addEventListener("DOMContentLoaded", function () {
    bindDrawerControls();
    bindGenericActions();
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
  });
})();
