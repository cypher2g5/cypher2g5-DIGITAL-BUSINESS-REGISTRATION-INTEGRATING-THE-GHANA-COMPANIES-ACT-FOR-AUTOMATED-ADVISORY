/**
 * As-you-type company-name guard for the registration forms.
 *
 * Watches the company-name field of every business type (sole proprietorship,
 * partnership, company limited by guarantee, company limited by shares) and asks
 * the server whether the name clashes with an existing registration — by exact
 * spelling OR by pronunciation ("MetaScholar" vs "Metasqolar"). A clash shows an
 * inline error and blocks the form from submitting.
 */
(function () {
  "use strict";

  var NAME_FIELDS = [
    "sole_business_name",
    "partnership_name",
    "g3b_company_name",
    "cls_company_name",
  ];
  var DEBOUNCE_MS = 300;

  function coreLength(value) {
    return (value || "").replace(/[^a-z0-9]/gi, "").length;
  }

  function setupField(input) {
    var originalName = (input.value || "").trim(); // edit mode: the form's own name
    var form = input.form;

    var feedback = document.createElement("div");
    feedback.className = "company-name-feedback is-idle";
    feedback.setAttribute("aria-live", "polite");
    input.insertAdjacentElement("afterend", feedback);

    var state = { status: "idle", message: "" }; // idle | checking | available | conflict
    var timer = null;
    var requestSeq = 0;

    function render() {
      feedback.className = "company-name-feedback is-" + state.status;
      feedback.textContent = state.message;
      var blocked = state.status === "conflict";
      input.classList.toggle("company-name-invalid", blocked);
      input.setCustomValidity(blocked ? state.message : "");
    }

    function runCheck() {
      var value = (input.value || "").trim();
      if (coreLength(value) < 2) {
        state = { status: "idle", message: "" };
        render();
        return;
      }
      state = { status: "checking", message: "Checking name availability…" };
      render();

      var mySeq = ++requestSeq;
      var url =
        "/check-company-name/?name=" + encodeURIComponent(value) +
        "&current=" + encodeURIComponent(originalName);

      fetch(url, { headers: { Accept: "application/json" }, credentials: "same-origin" })
        .then(function (res) { return res.ok ? res.json() : null; })
        .then(function (data) {
          if (mySeq !== requestSeq) return; // a newer keystroke superseded this one
          if (!data || !data.ok) {
            state = { status: "idle", message: "" };
            render();
            return;
          }
          if (data.available) {
            state = { status: "available", message: "✓ " + (data.message || "This name appears to be available.") };
          } else {
            state = { status: "conflict", message: "✕ " + (data.message || "This name is not allowed.") };
          }
          render();
        })
        .catch(function () {
          if (mySeq === requestSeq) {
            state = { status: "idle", message: "" };
            render();
          }
        });
    }

    input.addEventListener("input", function () {
      input.setCustomValidity(""); // don't block while they're still typing
      if (timer) clearTimeout(timer);
      timer = setTimeout(runCheck, DEBOUNCE_MS);
    });

    input.addEventListener("blur", function () {
      if (timer) clearTimeout(timer);
      runCheck();
    });

    if (form) {
      // Capture phase so we block before any payment/submit handler runs.
      form.addEventListener("submit", function (event) {
        // Saving a draft is always allowed, even with an in-progress name.
        var submitter = event.submitter;
        if (submitter && submitter.name === "action_name" && submitter.value === "save_draft") {
          return;
        }
        if (state.status === "conflict") {
          event.preventDefault();
          if (event.stopImmediatePropagation) event.stopImmediatePropagation();
          render();
          input.focus();
          try { input.reportValidity(); } catch (err) { /* older browsers */ }
        }
      }, true);
    }
  }

  function init() {
    NAME_FIELDS.forEach(function (fieldName) {
      var input = document.querySelector('input[name="' + fieldName + '"]');
      if (!input || input.getAttribute("data-name-check-bound") === "true") return;
      input.setAttribute("data-name-check-bound", "true");
      setupField(input);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
