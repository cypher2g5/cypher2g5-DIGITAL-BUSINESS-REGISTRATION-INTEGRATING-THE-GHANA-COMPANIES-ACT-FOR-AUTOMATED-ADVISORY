(function (global) {
  function collectTrackedElements(form) {
    const nodes = form.querySelectorAll(
      "input[required], select[required], textarea[required], [data-progress-track]"
    );
    return Array.from(new Set(Array.from(nodes)));
  }

  function isFieldFilled(el) {
    if (el.disabled) return true;
    if (el.type === "checkbox" || el.type === "radio") {
      return el.checked;
    }
    if (el.type === "file") {
      return Boolean(el.files && el.files.length > 0);
    }
    return Boolean((el.value || "").trim());
  }

  function computeProgress(form) {
    const elements = collectTrackedElements(form);
    if (elements.length === 0) return 100;
    let filled = 0;
    elements.forEach((el) => {
      if (isFieldFilled(el)) filled += 1;
    });
    return Math.round((filled / elements.length) * 100);
  }

  function levelFor(percent) {
    if (percent >= 100) return "done";
    if (percent >= 50) return "mid";
    return "low";
  }

  function initForm3Progress(form, options) {
    if (!form) return null;
    const opts = options || {};
    const bar = opts.barEl || (opts.barSelector ? form.querySelector(opts.barSelector) : null);
    const label = opts.labelEl || (opts.labelSelector ? form.querySelector(opts.labelSelector) : null);
    const submitBtn =
      opts.submitEl || form.querySelector(opts.submitSelector || 'button[type="submit"].form3-submit-btn');

    const observerConfig = {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["required", "disabled"],
    };
    let observer = null;

    function update() {
      // update() itself flips the submit button's `disabled` attribute, which is
      // one of the attributes this same observer watches — without disconnecting
      // first, that write re-triggers the observer, which schedules another
      // update(), forever. Disconnect for the duration of our own DOM writes so
      // we only ever react to *external* changes (new director blocks, a file
      // input's `required` being toggled, etc).
      if (observer) observer.disconnect();
      const percent = computeProgress(form);
      if (bar) {
        bar.style.width = `${percent}%`;
        bar.setAttribute("data-level", levelFor(percent));
        bar.setAttribute("aria-valuenow", String(percent));
      }
      if (label) {
        label.textContent = `${percent}% complete`;
      }
      if (submitBtn) {
        submitBtn.disabled = percent < 100;
        submitBtn.setAttribute("aria-disabled", percent < 100 ? "true" : "false");
      }
      if (observer) observer.observe(form, observerConfig);
      return percent;
    }

    let scheduled = false;
    function scheduleUpdate() {
      if (scheduled) return;
      scheduled = true;
      const raf = window.requestAnimationFrame || ((cb) => window.setTimeout(cb, 16));
      raf(() => {
        scheduled = false;
        update();
      });
    }

    form.addEventListener("input", scheduleUpdate);
    form.addEventListener("change", scheduleUpdate);

    if (typeof window.MutationObserver === "function") {
      observer = new MutationObserver(scheduleUpdate);
      observer.observe(form, observerConfig);
    }

    update();

    return { update, refresh: scheduleUpdate, observer };
  }

  global.initForm3Progress = initForm3Progress;
})(window);
