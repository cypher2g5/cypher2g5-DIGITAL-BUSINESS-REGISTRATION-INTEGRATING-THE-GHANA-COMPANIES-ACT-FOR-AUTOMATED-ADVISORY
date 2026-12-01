(function (global) {
  function initLimitedSharesForm3(root) {
    const form = (root || document).querySelector(".form3-limited-shares-form");
    if (!form || form.getAttribute("data-cls-bound") === "true") return;

    const pages = Array.from(form.querySelectorAll("[data-cls-page]"));
    const steps = Array.from(form.querySelectorAll("[data-cls-step]"));
    const prevBtn = form.querySelector("[data-cls-prev]");
    const nextBtn = form.querySelector("[data-cls-next]");
    const pageLabel = form.querySelector("[data-cls-page-label]");
    let currentPage = 1;
    const totalPages = pages.length || 4;

    function showPage(pageNum) {
      currentPage = Math.max(1, Math.min(pageNum, totalPages));
      pages.forEach((page) => {
        const num = Number(page.getAttribute("data-cls-page") || "0");
        page.hidden = num !== currentPage;
      });
      steps.forEach((step) => {
        const num = Number(step.getAttribute("data-cls-step") || "0");
        step.classList.toggle("is-active", num === currentPage);
        step.classList.toggle("is-complete", num < currentPage);
      });
      if (pageLabel) pageLabel.textContent = `Page ${currentPage} of ${totalPages}`;
      if (prevBtn) prevBtn.disabled = currentPage <= 1;
      if (nextBtn) {
        nextBtn.hidden = currentPage >= totalPages;
        nextBtn.textContent = "Next Page";
      }
      const panel = form.querySelector(".form3-guarantee-pages");
      if (panel) panel.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    function validateCurrentPage() {
      const page = form.querySelector(`[data-cls-page="${currentPage}"]`);
      if (!page) return true;
      const fields = page.querySelectorAll("input, select, textarea");
      for (const field of fields) {
        if (field.disabled || field.type === "hidden" || field.type === "file") continue;
        if (!field.checkValidity()) {
          field.reportValidity();
          return false;
        }
      }
      if (currentPage === 4 && typeof window.validateLimitedDirectorsShares === "function") {
        if (!window.validateLimitedDirectorsShares()) return false;
      }
      if (currentPage === 5 && typeof window.validateLimitedBeneficialOwners === "function") {
        if (!window.validateLimitedBeneficialOwners()) return false;
      }
      if (currentPage === 6 && typeof form._setClsSignatureDate === "function") {
        form._setClsSignatureDate(todayIsoDate());
      }
      return true;
    }

    if (prevBtn) prevBtn.addEventListener("click", () => showPage(currentPage - 1));
    if (nextBtn) {
      nextBtn.addEventListener("click", () => {
        if (!validateCurrentPage()) return;
        if (currentPage >= totalPages) return;
        showPage(currentPage + 1);
      });
    }
    steps.forEach((step) => {
      step.addEventListener("click", () => {
        const target = Number(step.getAttribute("data-cls-step") || "1");
        if (target > currentPage && !validateCurrentPage()) return;
        showPage(target <= currentPage ? target : currentPage + 1);
      });
    });

    bindInlineSignature(form);
    initSignatureDate(form);
    initCommencementDate(form);
    form.addEventListener("submit", function (event) {
      if (typeof form._setClsSignatureDate === "function") {
        form._setClsSignatureDate(todayIsoDate());
      }
      if (typeof window.validateLimitedDirectorsShares === "function" && !window.validateLimitedDirectorsShares()) {
        event.preventDefault();
        showPage(4);
        return;
      }
      if (typeof window.validateLimitedBeneficialOwners === "function" && !window.validateLimitedBeneficialOwners()) {
        event.preventDefault();
        showPage(5);
      }
    });
    bindPrincipalSameAsRegistered(form);
    bindDeclarationIlliterateToggle(form);
    showPage(1);
    form.setAttribute("data-cls-bound", "true");
  }

  function bindDeclarationIlliterateToggle(form) {
    const checkbox = form.querySelector("[data-cls-declaration-toggle]");
    const fieldsWrap = form.querySelector("[data-cls-declaration-fields]");
    if (!checkbox || !fieldsWrap) return;

    const fields = Array.from(fieldsWrap.querySelectorAll("input"));

    function applyState() {
      const applies = checkbox.checked;
      fieldsWrap.hidden = !applies;
      fields.forEach((field) => {
        field.required = applies;
        if (!applies) field.value = "";
      });
    }

    checkbox.addEventListener("change", applyState);
    applyState();
  }

  function bindPrincipalSameAsRegistered(form) {
    const checkbox = form.querySelector("#cls_co_principal_same_as_registered");
    if (!checkbox) return;

    const fieldPairs = [
      ["cls_co_registered_house_building_flat_lmb", "cls_co_principal_house_building_flat_lmb"],
      ["cls_co_registered_street", "cls_co_principal_street"],
      ["cls_co_registered_city", "cls_co_principal_city"],
      ["cls_co_registered_digital_address", "cls_co_principal_digital_address"],
    ];

    function copyRegisteredOfficeToPrincipal() {
      fieldPairs.forEach(([fromName, toName]) => {
        const sourceField = form.querySelector(`[name="${fromName}"]`);
        const targetField = form.querySelector(`[name="${toName}"]`);
        if (sourceField && targetField) {
          targetField.value = sourceField.value;
        }
      });

      const registeredRegion = form.querySelector("#cls_co_registered_region");
      const principalRegion = form.querySelector("#cls_co_principal_region");
      const registeredDistrict = form.querySelector("#cls_co_registered_district");
      const principalDistrict = form.querySelector("#cls_co_principal_district");

      if (principalRegion && registeredRegion) {
        principalRegion.value = registeredRegion.value;
        principalRegion.dispatchEvent(new Event("change"));
      }
      if (principalDistrict && registeredDistrict) {
        principalDistrict.value = registeredDistrict.value;
      }
    }

    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        copyRegisteredOfficeToPrincipal();
      }
    });
  }

  function formatDisplayDate(isoDate) {
    const parts = String(isoDate || "").split("-");
    if (parts.length !== 3) return isoDate || "";
    const year = parts[0];
    const month = parts[1];
    const day = parts[2];
    return `${month}/${day}/${year}`;
  }

  function todayIsoDate() {
    const now = new Date();
    const month = String(now.getMonth() + 1).padStart(2, "0");
    const day = String(now.getDate()).padStart(2, "0");
    return `${now.getFullYear()}-${month}-${day}`;
  }

  function initSignatureDate(form) {
    const hiddenInput = form.querySelector("[data-cls-signature-date-input]");
    const displayInput = form.querySelector("[data-cls-signature-date-display]");
    if (!hiddenInput) return;

    function applyDate(isoDate) {
      const value = isoDate || todayIsoDate();
      hiddenInput.value = value;
      if (displayInput) {
        displayInput.value = formatDisplayDate(value);
      }
    }

    applyDate((hiddenInput.value || "").trim() || todayIsoDate());
    form._setClsSignatureDate = applyDate;
  }

  function initCommencementDate(form) {
    const hiddenInput = form.querySelector("[data-cls-commencement-date-input]");
    const displayInput = form.querySelector("[data-cls-commencement-date-display]");
    if (!hiddenInput) return;
    const today = todayIsoDate();
    hiddenInput.value = today;
    if (displayInput) {
      displayInput.value = formatDisplayDate(today);
    }
  }

  function bindInlineSignature(form) {
    const canvas = form.querySelector("[data-cls-signature-canvas]");
    const hiddenInput = form.querySelector('[name="cls_signature_data"]');
    const clearBtn = form.querySelector("[data-cls-sign-clear]");
    if (!canvas || !hiddenInput) return;

    const ctx = canvas.getContext("2d");
    let isDrawing = false;
    let hasStroke = false;

    function ensureCanvas() {
      const ratio = window.devicePixelRatio || 1;
      const bounds = canvas.getBoundingClientRect();
      const w = Math.floor(bounds.width) || 560;
      const h = Math.floor(bounds.height) || 160;
      if (canvas.width !== Math.floor(w * ratio) || canvas.height !== Math.floor(h * ratio)) {
        canvas.width = Math.floor(w * ratio);
        canvas.height = Math.floor(h * ratio);
      }
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.strokeStyle = "#1b2e45";
      ctx.lineWidth = 1.2;
    }

    function persistSignature() {
      if (!hasStroke) {
        hiddenInput.value = "";
        return;
      }
      hiddenInput.value = canvas.toDataURL("image/png");
      hiddenInput.dispatchEvent(new Event("change", { bubbles: true }));
      if (typeof form._setClsSignatureDate === "function") {
        form._setClsSignatureDate(todayIsoDate());
      }
    }

    function clearCanvas() {
      ensureCanvas();
      const bounds = canvas.getBoundingClientRect();
      ctx.clearRect(0, 0, bounds.width, bounds.height);
      hasStroke = false;
      hiddenInput.value = "";
    }

    function loadExisting() {
      const existing = (hiddenInput.value || "").trim();
      if (!existing) return;
      const image = new Image();
      image.onload = function () {
        ensureCanvas();
        const bounds = canvas.getBoundingClientRect();
        ctx.clearRect(0, 0, bounds.width, bounds.height);
        ctx.drawImage(image, 0, 0, bounds.width, bounds.height);
        hasStroke = true;
      };
      image.src = existing;
    }

    canvas.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      event.preventDefault();
      ensureCanvas();
      canvas.setPointerCapture(event.pointerId);
      isDrawing = true;
      ctx.beginPath();
      ctx.moveTo(event.offsetX, event.offsetY);
    });
    canvas.addEventListener("pointermove", (event) => {
      if (!isDrawing) return;
      event.preventDefault();
      ctx.lineTo(event.offsetX, event.offsetY);
      ctx.stroke();
      hasStroke = true;
    });
    const stop = () => {
      if (!isDrawing) return;
      isDrawing = false;
      persistSignature();
    };
    canvas.addEventListener("pointerup", stop);
    canvas.addEventListener("pointerleave", stop);
    if (clearBtn) clearBtn.addEventListener("click", clearCanvas);
    window.addEventListener("resize", loadExisting);
    loadExisting();
  }

  global.initLimitedSharesForm3 = initLimitedSharesForm3;
})(window);
