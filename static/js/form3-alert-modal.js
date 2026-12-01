(function (global) {
  let modalEl = null;
  let titleEl = null;
  let messageEl = null;
  let okBtn = null;
  let closeBtn = null;
  let bound = false;
  let lastFocused = null;

  function close() {
    if (!modalEl) return;
    modalEl.classList.remove("open");
    modalEl.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    if (lastFocused && typeof lastFocused.focus === "function") {
      lastFocused.focus();
    }
    lastFocused = null;
  }

  function bindOnce() {
    if (bound || !modalEl) return;
    bound = true;
    if (okBtn) okBtn.addEventListener("click", close);
    if (closeBtn) closeBtn.addEventListener("click", close);
    modalEl.addEventListener("click", (event) => {
      if (event.target === modalEl) close();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && modalEl.classList.contains("open")) close();
    });
  }

  function ensureModal() {
    if (modalEl) return;
    modalEl = document.getElementById("form3AlertModal");
    if (!modalEl) return;
    titleEl = modalEl.querySelector("[data-form3-alert-title]");
    messageEl = modalEl.querySelector("[data-form3-alert-message]");
    okBtn = modalEl.querySelector("[data-form3-alert-ok]");
    closeBtn = modalEl.querySelector("[data-form3-alert-close]");
    bindOnce();
  }

  // Drop-in replacement for window.alert() used across the Form 3 / Form 3B
  // validation flows -- every call site already does `alert(msg); return
  // false;` (or similar), so this only needs to display the message; it does
  // not need to block script execution the way window.alert() does.
  global.form3Alert = function form3Alert(message, title) {
    ensureModal();
    if (!modalEl || !messageEl) {
      window.alert(message);
      return;
    }
    if (titleEl) titleEl.textContent = title || "Please check your entry";
    messageEl.textContent = message;
    lastFocused = document.activeElement;
    modalEl.classList.add("open");
    modalEl.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    if (okBtn) okBtn.focus();
  };
})(window);
