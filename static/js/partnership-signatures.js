(function (global) {
  function partnerSignatureFieldName(index) {
    return `part_partner${index}_signature_data`;
  }

  function PartnershipSignatureModal() {
    this.modal = document.getElementById("partnershipSignatureModal");
    this.canvas = document.getElementById("partnershipSignatureCanvas");
    this.titleEl = document.getElementById("partnershipSignatureModalTitle");
    this.clearBtn = document.getElementById("partnershipSignatureClearBtn");
    this.saveBtn = document.getElementById("partnershipSignatureSaveBtn");
    this.activeIndex = null;
    this.hasStroke = false;
    this.isDrawing = false;
    this.ctx = this.canvas ? this.canvas.getContext("2d") : null;
    this.onSave = null;
  }

  PartnershipSignatureModal.prototype.ensureCanvasReady = function ensureCanvasReady() {
    if (!this.canvas || !this.ctx) return;
    const ratio = window.devicePixelRatio || 1;
    const bounds = this.canvas.getBoundingClientRect();
    const w = Math.floor(bounds.width) || 560;
    const h = Math.floor(bounds.height) || 180;
    if (this.canvas.width !== Math.floor(w * ratio) || this.canvas.height !== Math.floor(h * ratio)) {
      this.canvas.width = Math.floor(w * ratio);
      this.canvas.height = Math.floor(h * ratio);
    }
    this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    this.ctx.lineCap = "round";
    this.ctx.lineJoin = "round";
    this.ctx.strokeStyle = "#1b2e45";
    this.ctx.lineWidth = 1.2;
  };

  PartnershipSignatureModal.prototype.clearCanvas = function clearCanvas() {
    if (!this.canvas || !this.ctx) return;
    const bounds = this.canvas.getBoundingClientRect();
    this.ctx.clearRect(0, 0, bounds.width, bounds.height);
    this.hasStroke = false;
  };

  PartnershipSignatureModal.prototype.loadSignature = function loadSignature(dataUrl) {
    if (!this.canvas || !this.ctx || !dataUrl) {
      this.clearCanvas();
      return;
    }
    const image = new Image();
    image.onload = () => {
      this.ensureCanvasReady();
      const bounds = this.canvas.getBoundingClientRect();
      this.ctx.clearRect(0, 0, bounds.width, bounds.height);
      this.ctx.drawImage(image, 0, 0, bounds.width, bounds.height);
      this.hasStroke = true;
    };
    image.src = dataUrl;
  };

  PartnershipSignatureModal.prototype.open = function open(index, existingData, onSave) {
    if (!this.modal || !this.canvas) return;
    this.activeIndex = index;
    this.onSave = onSave;
    this.hasStroke = Boolean(existingData);
    if (this.titleEl) {
      this.titleEl.textContent = `Partner ${index} — Sign Online`;
    }
    this.modal.classList.add("open");
    this.modal.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    window.requestAnimationFrame(() => {
      if (existingData) {
        this.loadSignature(existingData);
      } else {
        this.ensureCanvasReady();
        this.clearCanvas();
      }
    });
  };

  PartnershipSignatureModal.prototype.close = function close() {
    if (!this.modal) return;
    this.modal.classList.remove("open");
    this.modal.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    this.activeIndex = null;
    this.onSave = null;
    this.isDrawing = false;
  };

  PartnershipSignatureModal.prototype.bind = function bind() {
    if (!this.modal || !this.canvas || !this.ctx) return;

    this.modal.querySelectorAll("[data-partnership-signature-close]").forEach((button) => {
      button.addEventListener("click", () => this.close());
    });
    this.modal.addEventListener("click", (event) => {
      if (event.target === this.modal) this.close();
    });

    if (this.clearBtn) {
      this.clearBtn.addEventListener("click", () => this.clearCanvas());
    }

    if (this.saveBtn) {
      this.saveBtn.addEventListener("click", () => {
        if (!this.hasStroke) {
          window.form3Alert("Please provide a signature before saving.");
          return;
        }
        const dataUrl = this.canvas.toDataURL("image/png");
        if (typeof this.onSave === "function" && this.activeIndex) {
          this.onSave(this.activeIndex, dataUrl);
        }
        this.close();
      });
    }

    this.canvas.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      event.preventDefault();
      this.ensureCanvasReady();
      this.canvas.setPointerCapture(event.pointerId);
      this.isDrawing = true;
      this.ctx.beginPath();
      this.ctx.moveTo(event.offsetX, event.offsetY);
    });

    this.canvas.addEventListener("pointermove", (event) => {
      if (!this.isDrawing) return;
      event.preventDefault();
      this.ctx.lineTo(event.offsetX, event.offsetY);
      this.ctx.stroke();
      this.hasStroke = true;
    });

    const stopDrawing = () => {
      this.isDrawing = false;
    };
    this.canvas.addEventListener("pointerup", stopDrawing);
    this.canvas.addEventListener("pointerleave", stopDrawing);
    this.canvas.addEventListener("pointercancel", stopDrawing);
  };

  function dispatchSignaturePersist(hidden) {
    if (!hidden) return;
    hidden.dispatchEvent(new Event("input", { bubbles: true }));
    hidden.dispatchEvent(new Event("change", { bubbles: true }));
  }

  function updatePartnerSignatureUi(index, value) {
    const preview = document.querySelector(`[data-partner-signature-preview-for="${index}"]`);
    const status = document.querySelector(`[data-partner-signature-status-for="${index}"]`);
    if (preview) {
      if (value) {
        preview.src = value;
        preview.hidden = false;
      } else {
        preview.removeAttribute("src");
        preview.hidden = true;
      }
    }
    if (status) {
      status.textContent = value ? "Signature saved" : "Signature required";
      status.classList.toggle("is-complete", Boolean(value));
    }
  }

  function bindWitnessSignature(draftData) {
    const wrap = document.querySelector("[data-part-witness-signature]");
    const canvas = wrap ? wrap.querySelector("[data-part-witness-signature-canvas]") : null;
    const hiddenInput = document.getElementById("part_witness_signature_data");
    const clearBtn = wrap ? wrap.querySelector("[data-part-witness-sign-clear]") : null;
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
        dispatchSignaturePersist(hiddenInput);
        return;
      }
      hiddenInput.value = canvas.toDataURL("image/png");
      dispatchSignaturePersist(hiddenInput);
    }

    function clearCanvas() {
      ensureCanvas();
      const bounds = canvas.getBoundingClientRect();
      ctx.clearRect(0, 0, bounds.width, bounds.height);
      hasStroke = false;
      hiddenInput.value = "";
      dispatchSignaturePersist(hiddenInput);
    }

    function loadExisting() {
      const existing = (hiddenInput.value || (draftData && draftData.part_witness_signature_data) || "").trim();
      if (!existing) return;
      hiddenInput.value = existing;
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

  const modal = new PartnershipSignatureModal();
  modal.bind();

  function bindPartnerSignatureButtons(scope, draftData, signatureStore) {
    (scope || document).querySelectorAll("[data-open-partner-signature]").forEach((button) => {
      if (button.dataset.signatureBound === "true") return;
      button.dataset.signatureBound = "true";
      button.addEventListener("click", () => {
        const index = Number(button.getAttribute("data-open-partner-signature") || "0");
        if (!index) return;
        const hidden = document.getElementById(partnerSignatureFieldName(index));
        const draftValue = draftData && draftData[partnerSignatureFieldName(index)];
        const existing = (hidden && hidden.value) || signatureStore[index] || draftValue || "";
        modal.open(index, existing, (partnerIndex, dataUrl) => {
          const target = document.getElementById(partnerSignatureFieldName(partnerIndex));
          if (target) {
            target.value = dataUrl;
            dispatchSignaturePersist(target);
          }
          signatureStore[partnerIndex] = dataUrl;
          updatePartnerSignatureUi(partnerIndex, dataUrl);
        });
      });
    });

    (scope || document).querySelectorAll("[id^='part_partner'][id$='_signature_data']").forEach((hidden) => {
      const match = /^part_partner(\d+)_signature_data$/.exec(hidden.id || "");
      if (!match) return;
      const index = Number(match[1]);
      const draftValue = draftData && draftData[hidden.id];
      const value = hidden.value || signatureStore[index] || draftValue || "";
      if (value && hidden.value !== value) {
        hidden.value = value;
      }
      if (value) {
        signatureStore[index] = value;
        updatePartnerSignatureUi(index, value);
      }
    });
  }

  function initPartnershipSignatures(draftData) {
    const store = {};
    bindWitnessSignature(draftData || {});
    bindPartnerSignatureButtons(document, draftData, store);
    document.addEventListener("partnership-partners-rendered", (event) => {
      const root = (event.detail && event.detail.root) || document;
      bindPartnerSignatureButtons(root, draftData, store);
    });
  }

  global.initPartnershipSignatures = initPartnershipSignatures;
})(window);
