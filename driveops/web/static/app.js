/* DriveOps admin UI - vanilla JS, no frameworks, no CDN. */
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
      return res.json().catch(function () { throw { message: T.js_unexpected || "bad response", code: res.status }; });
    }).then(function (json) {
      if (!json || typeof json.ok !== "boolean") throw { message: T.js_unexpected || "bad response" };
      if (!json.ok) {
        if (json.code === 401 && AUTH_FREE_URLS.indexOf(url) === -1) {
          window.location.href = "/login";
          throw { message: json.error, code: 401 };
        }
        throw { message: json.error || "error", code: json.code };
      }
      return json.data;
    }, function () {
      throw { message: T.js_network || "network error" };
    });
  }

  /* ---------- drawers ---------- */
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

  function resetForm(form) {
    form.reset();
    $all("input[type=hidden]", form).forEach(function (i) { i.value = ""; });
    var dup = $("#order-dup-warning");
    if (dup) { dup.hidden = true; }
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
      $("#order-card").value = payload.card_id || "";
      $("#order-note").value = payload.note || "";
      var dup = $("#order-dup-warning");
      if (dup) dup.hidden = true;
    }
    var dupWarn = $("#order-dup-warning");
    if (dupWarn) dupWarn.hidden = true;
  }

  function bindGenericActions() {
    // user menu
    var userBtn = $("#user-btn");
    var menu = $("#user-menu");
    if (userBtn && menu) {
      userBtn.addEventListener("click", function (e) {
        e.stopPropagation();
        menu.hidden = !menu.hidden;
      });
      document.addEventListener("click", function () { menu.hidden = true; });
    }
    // mobile nav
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
    // change password + logout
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

  /* ---------- page: login ---------- */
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
        err.textContent = ex.message || (T.js_login_failed || "login failed");
        err.hidden = false;
      });
    });
  }

  /* ---------- page: setup ---------- */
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
        err.textContent = T.js_pw_mismatch || "password mismatch";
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

  /* ---------- page: shared (password modal) ---------- */
  function initPasswordModal() {
    var form = $("#pw-form");
    if (!form) return;
    form.addEventListener("submit", function (e) {
      e.preventDefault();
      var err = $("#pw-err");
      err.hidden = true;
      var pw = $("#pw-new").value;
      if (pw !== $("#pw-new2").value) {
        err.textContent = T.js_pw_mismatch || "password mismatch";
        err.hidden = false;
        return;
      }
      api("POST", "/api/v1/auth/password", {
        current_password: $("#pw-current").value,
        new_password: pw
      }).then(function () {
        form.reset();
        $("#pw-backdrop").hidden = true;
        toast(T.pw_ok || "password updated", "success");
      }).catch(function (ex) {
        err.textContent = ex.message || "error";
        err.hidden = false;
      });
    });
  }

  /* ---------- page: platforms ---------- */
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
        toast(T.js_saved || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T.js_save_failed || "save failed") + "：" + ex.message, "error");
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
        var msg = (T.platforms_delete_warn || "confirm delete?")
          .replace("{name}", item.name).replace("{n}", item.order_count);
        if (!window.confirm(msg)) return;
        api("DELETE", "/api/v1/platforms/" + item.id + "?confirm=true")
          .then(function () { toast(T.js_deleted || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });
  }

  /* ---------- page: shifts ---------- */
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
        toast(T.js_saved || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        toast((T.js_save_failed || "save failed") + "：" + ex.message, "error");
      });
    });

    $all('[data-action="delete-shift"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        var item = JSON.parse(btn.getAttribute("data-payload"));
        var msg = (T.shifts_delete_warn || "confirm delete?").replace("{n}", item.order_count);
        if (!window.confirm(msg)) return;
        api("DELETE", "/api/v1/shifts/" + encodeURIComponent(item.work_date) + "?confirm=true")
          .then(function () { toast(T.js_deleted || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });
  }

  /* ---------- page: orders ---------- */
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
      var body = {
        shift_date: $("#order-shift").value,
        platform_id: parseInt($("#order-platform").value, 10),
        accepted_time: $("#order-accepted").value,
        completed_time: $("#order-completed").value || null,
        amount: $("#order-amount").value.trim(),
        received_amount: received === "" ? null : received,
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
        toast(T.js_saved || "saved", "success");
        window.location.reload();
      }).catch(function (ex) {
        if (ex.code === 409) {
          $("#order-dup-detail").textContent = ex.message;
          $("#order-dup-warning").hidden = false;
        }
        toast((T.js_save_failed || "save failed") + "：" + ex.message, "error");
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
        $("#order-card").value = item.card_id || "";
        $("#order-note").value = item.note || "";
        var received = $("#order-received");
        if (received) received.focus();
        openDrawer("order-drawer");
      });
    });

    $all('[data-action="delete-order"]').forEach(function (btn) {
      btn.addEventListener("click", function () {
        if (!window.confirm(T.js_delete_confirm || "confirm delete?")) return;
        var item = JSON.parse(btn.getAttribute("data-payload"));
        api("DELETE", "/api/v1/orders/" + item.id + "?confirm=true")
          .then(function () { toast(T.js_deleted || "deleted", "success"); window.location.reload(); })
          .catch(function (ex) { toast(ex.message, "error"); });
      });
    });
  }

  /* ---------- boot ---------- */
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
  });
})();
