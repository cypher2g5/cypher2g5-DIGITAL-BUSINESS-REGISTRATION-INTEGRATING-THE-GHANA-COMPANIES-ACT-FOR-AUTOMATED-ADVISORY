(function (global) {
  function initGuaranteeForm3b(root) {
    const form = (root || document).querySelector(".form3-guarantee-form");
    if (!form || form.getAttribute("data-form3b-bound") === "true") return;

    const pages = Array.from(form.querySelectorAll("[data-form3b-page]"));
    const steps = Array.from(form.querySelectorAll("[data-form3b-step]"));
    const prevBtn = form.querySelector("[data-form3b-prev]");
    const nextBtn = form.querySelector("[data-form3b-next]");
    const pageLabel = form.querySelector("[data-form3b-page-label]");
    let currentPage = 1;
    const totalPages = pages.length || 4;

    function showPage(pageNum) {
      currentPage = Math.max(1, Math.min(pageNum, totalPages));
      pages.forEach((page) => {
        const num = Number(page.getAttribute("data-form3b-page") || "0");
        page.hidden = num !== currentPage;
      });
      steps.forEach((step) => {
        const num = Number(step.getAttribute("data-form3b-step") || "0");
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
      const page = form.querySelector(`[data-form3b-page="${currentPage}"]`);
      if (!page) return true;
      const fields = page.querySelectorAll("input, select, textarea");
      for (const field of fields) {
        if (field.disabled || field.type === "hidden" || field.type === "file") continue;
        if (!field.checkValidity()) {
          field.reportValidity();
          return false;
        }
      }
      if (currentPage === 4 && typeof window.validateGuaranteeDirectors === "function") {
        if (!window.validateGuaranteeDirectors()) return false;
      }
      if (currentPage === 5 && typeof window.validateGuaranteeBeneficialOwners === "function") {
        if (!window.validateGuaranteeBeneficialOwners()) return false;
      }
      if (currentPage === 6 && typeof form._setG3bSignatureDate === "function") {
        form._setG3bSignatureDate(todayIsoDate());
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
        const target = Number(step.getAttribute("data-form3b-step") || "1");
        if (target > currentPage && !validateCurrentPage()) return;
        showPage(target <= currentPage ? target : currentPage + 1);
      });
    });

    bindInlineSignature(form);
    initSignatureDate(form);
    initCommencementDate(form);
    form.addEventListener("submit", function (event) {
      if (typeof form._setG3bSignatureDate === "function") {
        form._setG3bSignatureDate(todayIsoDate());
      }
      if (typeof window.validateGuaranteeDirectors === "function" && !window.validateGuaranteeDirectors()) {
        event.preventDefault();
        showPage(4);
        return;
      }
      if (typeof window.validateGuaranteeBeneficialOwners === "function" && !window.validateGuaranteeBeneficialOwners()) {
        event.preventDefault();
        showPage(5);
      }
    });
    bindPrincipalSameAsRegistered(form);
    showPage(1);
    form.setAttribute("data-form3b-bound", "true");
  }

  function bindPrincipalSameAsRegistered(form) {
    const checkbox = form.querySelector("#g3b_co_principal_same_as_registered");
    if (!checkbox) return;

    const fieldPairs = [
      ["g3b_co_registered_house_building_flat_lmb", "g3b_co_principal_house_building_flat_lmb"],
      ["g3b_co_registered_street", "g3b_co_principal_street"],
      ["g3b_co_registered_city", "g3b_co_principal_city"],
      ["g3b_co_registered_digital_address", "g3b_co_principal_digital_address"],
    ];

    function copyRegisteredOfficeToPrincipal() {
      fieldPairs.forEach(([fromName, toName]) => {
        const sourceField = form.querySelector(`[name="${fromName}"]`);
        const targetField = form.querySelector(`[name="${toName}"]`);
        if (sourceField && targetField) {
          targetField.value = sourceField.value;
        }
      });

      const registeredRegion = form.querySelector("#g3b_co_registered_region");
      const principalRegion = form.querySelector("#g3b_co_principal_region");
      const registeredDistrict = form.querySelector("#g3b_co_registered_district");
      const principalDistrict = form.querySelector("#g3b_co_principal_district");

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
    const hiddenInput = form.querySelector("[data-g3b-signature-date-input]");
    const displayInput = form.querySelector("[data-g3b-signature-date-display]");
    if (!hiddenInput) return;

    function applyDate(isoDate) {
      const value = isoDate || todayIsoDate();
      hiddenInput.value = value;
      if (displayInput) {
        displayInput.value = formatDisplayDate(value);
      }
    }

    applyDate((hiddenInput.value || "").trim() || todayIsoDate());
    form._setG3bSignatureDate = applyDate;
  }

  function initCommencementDate(form) {
    const hiddenInput = form.querySelector("[data-g3b-commencement-date-input]");
    const displayInput = form.querySelector("[data-g3b-commencement-date-display]");
    if (!hiddenInput) return;
    const today = todayIsoDate();
    hiddenInput.value = today;
    if (displayInput) {
      displayInput.value = formatDisplayDate(today);
    }
  }

  function bindInlineSignature(form) {
    const canvas = form.querySelector("[data-g3b-signature-canvas]");
    const hiddenInput = form.querySelector('[name="g3b_signature_data"]');
    const clearBtn = form.querySelector("[data-g3b-sign-clear]");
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
      if (typeof form._setG3bSignatureDate === "function") {
        form._setG3bSignatureDate(todayIsoDate());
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

  global.initGuaranteeForm3b = initGuaranteeForm3b;
})(window);
