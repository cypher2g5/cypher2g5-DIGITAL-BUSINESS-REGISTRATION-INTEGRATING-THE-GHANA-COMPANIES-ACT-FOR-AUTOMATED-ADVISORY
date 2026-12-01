(function () {
  const MIN_DIRECTORS = 2;
  const MAX_DIRECTORS = 20;
  const TITLES = ["Mr", "Mrs", "Miss", "Ms", "Dr"];
  const DIRECTOR_FIELDS = [
    "title",
    "first_name",
    "middle_name",
    "last_name",
    "gender",
    "dob",
    "nationality",
    "resident",
    "mobile1",
    "phone1",
    "email",
    "occupation",
    "house_number",
    "region",
    "district",
    "city",
    "box_number",
    "digital_address",
  ];
  const PERSON_EXTRA_FIELDS = ["occupation", "house_number", "region", "district", "city", "box_number", "digital_address"];

  function directorFieldName(index, field) {
    return `g3b_director${index}_${field}`;
  }

  function secretaryFieldName(field) {
    return `g3b_secretary_${field}`;
  }

  function buildExtraFieldsHtml(nameFn, v) {
    return `
      <label>Occupation <input name="${nameFn("occupation")}" value="${escapeAttr(v.occupation)}" /></label>
      <label>House Number <input name="${nameFn("house_number")}" value="${escapeAttr(v.house_number)}" /></label>
      <label>City <input name="${nameFn("city")}" value="${escapeAttr(v.city)}" /></label>
      <label>Region
        <select name="${nameFn("region")}" id="${nameFn("region")}" data-smart-region data-district-target="${nameFn("district")}" data-region-value="${escapeAttr(v.region)}">
          <option value="">Select region</option>
        </select>
      </label>
      <label>District
        <select name="${nameFn("district")}" id="${nameFn("district")}" data-district-value="${escapeAttr(v.district)}">
          <option value="">Select district</option>
        </select>
      </label>
      <label>Box Number <input name="${nameFn("box_number")}" value="${escapeAttr(v.box_number)}" /></label>
      <label>Digital Address <input name="${nameFn("digital_address")}" value="${escapeAttr(v.digital_address)}" /></label>
    `;
  }

  function escapeAttr(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;");
  }

  function buildTitleOptions(selected) {
    return TITLES.map((title) => {
      const isSelected = title === selected ? " selected" : "";
      return `<option${isSelected}>${title}</option>`;
    }).join("");
  }

  function buildDirectorBlock(index, values, options) {
    const canRemove = options.canRemove;
    const signatureProvided = Boolean(options.signatureData);
    const v = values || {};
    const removeBtn = canRemove
      ? `<button type="button" class="form3-inline-remove-btn" data-remove-guarantee-director="${index}" aria-label="Remove director ${index}">Remove</button>`
      : "";
    const docGroup = buildDirectorDocGroup(index, options.existingDocs || {});

    return `
      <div class="form3-block form3-director-block" data-guarantee-director-index="${index}">
        <div class="form3-director-head">
          <h5>Director ${index}</h5>
          ${removeBtn}
        </div>
        <div class="form3-grid three-col">
          <label>Title
            <select name="${directorFieldName(index, "title")}">${buildTitleOptions(v.title || "Mr")}</select>
          </label>
          <label>*First Name <input name="${directorFieldName(index, "first_name")}" value="${escapeAttr(v.first_name)}" required /></label>
          <label>Middle Name <input name="${directorFieldName(index, "middle_name")}" value="${escapeAttr(v.middle_name)}" /></label>
          <label>*Last Name <input name="${directorFieldName(index, "last_name")}" value="${escapeAttr(v.last_name)}" required /></label>
          <label>Gender
            <select name="${directorFieldName(index, "gender")}">
              <option${v.gender === "Female" ? " selected" : ""}>Female</option>
              <option${!v.gender || v.gender === "Male" ? " selected" : ""}>Male</option>
            </select>
          </label>
          <label>Date of Birth <input type="date" name="${directorFieldName(index, "dob")}" value="${escapeAttr(v.dob)}" /></label>
          <label>Nationality <input name="${directorFieldName(index, "nationality")}" value="${escapeAttr(v.nationality || "Ghanaian")}" /></label>
          <label>Resident in Ghana
            <select name="${directorFieldName(index, "resident")}" class="form3-director-resident">
              <option${!v.resident || v.resident === "Yes" ? " selected" : ""}>Yes</option>
              <option${v.resident === "No" ? " selected" : ""}>No</option>
            </select>
          </label>
          <label>Mobile Number 1 <input name="${directorFieldName(index, "mobile1")}" value="${escapeAttr(v.mobile1)}" /></label>
          <label>Phone Number 1 <input name="${directorFieldName(index, "phone1")}" value="${escapeAttr(v.phone1)}" /></label>
          <label>E-mail Address <input type="email" name="${directorFieldName(index, "email")}" value="${escapeAttr(v.email)}" /></label>
          ${buildExtraFieldsHtml((field) => directorFieldName(index, field), v)}
        </div>
        ${docGroup}
        <div class="form3-director-signature-row">
          <input type="hidden" name="${directorFieldName(index, "signature_data")}" id="${directorFieldName(index, "signature_data")}" data-progress-track />
          <button type="button" class="btn btn-gray form3-director-sign-btn" data-open-guarantee-director-signature="${index}">Sign Online</button>
          <img class="form3-director-sign-preview" data-guarantee-signature-preview-for="${index}" alt="" hidden />
          <span class="form3-director-sign-status${signatureProvided ? " is-complete" : ""}" data-guarantee-signature-status-for="${index}">
            ${signatureProvided ? "Signature saved" : "Signature required"}
          </span>
        </div>
      </div>
    `;
  }

  function buildDirectorDocGroup(index, existingDocs) {
    const frontKey = `g3b_director${index}_ghana_card_front`;
    const backKey = `g3b_director${index}_ghana_card_back`;
    const frontExisting = existingDocs[frontKey];
    const backExisting = existingDocs[backKey];
    const frontRequired = frontExisting ? "" : " required";
    const backRequired = backExisting ? "" : " required";
    const frontLabel = frontExisting
      ? `Current file: ${frontExisting.file_name || "Uploaded file"} (choose new file to replace)`
      : "No file selected";
    const backLabel = backExisting
      ? `Current file: ${backExisting.file_name || "Uploaded file"} (choose new file to replace)`
      : "No file selected";

    return `
      <article class="form3-director-doc-group" data-guarantee-director-doc-index="${index}">
        <h5 class="form3-director-doc-title">Director ${index} — Ghana Card</h5>
        <div class="form3-docs-grid">
          <article class="form3-doc-item">
            <p class="form3-doc-label">Ghana Card (Front) <span class="required-mark">*</span></p>
            <label class="form3-doc-picker" for="${frontKey}">Choose file</label>
            <input class="form3-doc-input" id="${frontKey}" type="file" name="${frontKey}" accept=".jpg,.jpeg,.png,.webp,.pdf"${frontRequired} />
            <small class="form3-file-name" data-file-name-for="${frontKey}">${frontLabel}</small>
          </article>
          <article class="form3-doc-item">
            <p class="form3-doc-label">Ghana Card (Back) <span class="required-mark">*</span></p>
            <label class="form3-doc-picker" for="${backKey}">Choose file</label>
            <input class="form3-doc-input" id="${backKey}" type="file" name="${backKey}" accept=".jpg,.jpeg,.png,.webp,.pdf"${backRequired} />
            <small class="form3-file-name" data-file-name-for="${backKey}">${backLabel}</small>
          </article>
        </div>
      </article>
    `;
  }

  function readDirectorValues(root, index, draftData) {
    const prefix = `g3b_director${index}_`;
    const values = {};
    DIRECTOR_FIELDS.forEach((field) => {
      const name = `${prefix}${field}`;
      const node = root.querySelector(`[name="${name}"]`);
      if (node) {
        values[field] = node.type === "checkbox" ? (node.checked ? "on" : "") : node.value;
      } else if (draftData && Object.prototype.hasOwnProperty.call(draftData, name)) {
        values[field] = draftData[name];
      }
    });
    return values;
  }

  function buildSecretaryBlock(values, options) {
    const v = values || {};
    const signatureProvided = Boolean(options.signatureData);
    const docGroup = buildSecretaryDocGroup(options.existingDocs || {});

    return `
      <div class="form3-block form3-director-block" data-guarantee-secretary-block>
        <div class="form3-grid three-col">
          <label>Title
            <select name="${secretaryFieldName("title")}">${buildTitleOptions(v.title || "Mr")}</select>
          </label>
          <label>*First Name <input name="${secretaryFieldName("first_name")}" value="${escapeAttr(v.first_name)}" required /></label>
          <label>Middle Name <input name="${secretaryFieldName("middle_name")}" value="${escapeAttr(v.middle_name)}" /></label>
          <label>*Last Name <input name="${secretaryFieldName("last_name")}" value="${escapeAttr(v.last_name)}" required /></label>
          <label>Gender
            <select name="${secretaryFieldName("gender")}">
              <option${v.gender === "Female" ? " selected" : ""}>Female</option>
              <option${!v.gender || v.gender === "Male" ? " selected" : ""}>Male</option>
            </select>
          </label>
          <label>Date of Birth <input type="date" name="${secretaryFieldName("dob")}" value="${escapeAttr(v.dob)}" /></label>
          <label>Nationality <input name="${secretaryFieldName("nationality")}" value="${escapeAttr(v.nationality || "Ghanaian")}" /></label>
          <label>Resident in Ghana
            <select name="${secretaryFieldName("resident")}" class="form3-director-resident">
              <option${!v.resident || v.resident === "Yes" ? " selected" : ""}>Yes</option>
              <option${v.resident === "No" ? " selected" : ""}>No</option>
            </select>
          </label>
          <label>Mobile Number 1 <input name="${secretaryFieldName("mobile1")}" value="${escapeAttr(v.mobile1)}" /></label>
          <label>Phone Number 1 <input name="${secretaryFieldName("phone1")}" value="${escapeAttr(v.phone1)}" /></label>
          <label>E-mail Address <input type="email" name="${secretaryFieldName("email")}" value="${escapeAttr(v.email)}" /></label>
          ${buildExtraFieldsHtml((field) => secretaryFieldName(field), v)}
        </div>
        ${docGroup}
        <div class="form3-director-signature-row">
          <input type="hidden" name="${secretaryFieldName("signature_data")}" id="${secretaryFieldName("signature_data")}" data-progress-track />
          <button type="button" class="btn btn-gray form3-director-sign-btn" data-open-guarantee-secretary-signature>Sign Online</button>
          <img class="form3-director-sign-preview" data-guarantee-secretary-signature-preview alt="" hidden />
          <span class="form3-director-sign-status${signatureProvided ? " is-complete" : ""}" data-guarantee-secretary-signature-status>
            ${signatureProvided ? "Signature saved" : "Signature required"}
          </span>
        </div>
      </div>
    `;
  }

  function buildSecretaryDocGroup(existingDocs) {
    const frontKey = "g3b_secretary_ghana_card_front";
    const backKey = "g3b_secretary_ghana_card_back";
    const frontExisting = existingDocs[frontKey];
    const backExisting = existingDocs[backKey];
    const frontRequired = frontExisting ? "" : " required";
    const backRequired = backExisting ? "" : " required";
    const frontLabel = frontExisting
      ? `Current file: ${frontExisting.file_name || "Uploaded file"} (choose new file to replace)`
      : "No file selected";
    const backLabel = backExisting
      ? `Current file: ${backExisting.file_name || "Uploaded file"} (choose new file to replace)`
      : "No file selected";

    return `
      <article class="form3-director-doc-group">
        <h5 class="form3-director-doc-title">Secretary — Ghana Card</h5>
        <div class="form3-docs-grid">
          <article class="form3-doc-item">
            <p class="form3-doc-label">Ghana Card (Front) <span class="required-mark">*</span></p>
            <label class="form3-doc-picker" for="${frontKey}">Choose file</label>
            <input class="form3-doc-input" id="${frontKey}" type="file" name="${frontKey}" accept=".jpg,.jpeg,.png,.webp,.pdf"${frontRequired} />
            <small class="form3-file-name" data-file-name-for="${frontKey}">${frontLabel}</small>
          </article>
          <article class="form3-doc-item">
            <p class="form3-doc-label">Ghana Card (Back) <span class="required-mark">*</span></p>
            <label class="form3-doc-picker" for="${backKey}">Choose file</label>
            <input class="form3-doc-input" id="${backKey}" type="file" name="${backKey}" accept=".jpg,.jpeg,.png,.webp,.pdf"${backRequired} />
            <small class="form3-file-name" data-file-name-for="${backKey}">${backLabel}</small>
          </article>
        </div>
      </article>
    `;
  }

  function readSecretaryValues(root, draftData) {
    const values = {};
    DIRECTOR_FIELDS.forEach((field) => {
      const name = secretaryFieldName(field);
      const node = root.querySelector(`[name="${name}"]`);
      if (node) {
        values[field] = node.type === "checkbox" ? (node.checked ? "on" : "") : node.value;
      } else if (draftData && Object.prototype.hasOwnProperty.call(draftData, name)) {
        values[field] = draftData[name];
      }
    });
    return values;
  }

  function detectDirectorCount(draftData) {
    let count = Number((draftData && draftData.g3b_directors_count) || 0);
    if (!Number.isFinite(count) || count < MIN_DIRECTORS) {
      count = MIN_DIRECTORS;
    }
    if (draftData && typeof draftData === "object") {
      Object.keys(draftData).forEach((key) => {
        const match = /^g3b_director(\d+)_/.exec(key);
        if (match) {
          count = Math.max(count, Number(match[1]) || 0);
        }
      });
    }
    return Math.min(Math.max(count, MIN_DIRECTORS), MAX_DIRECTORS);
  }

  function GuaranteeDirectorSignatureModal() {
    this.modal = document.getElementById("guaranteeDirectorSignatureModal");
    this.canvas = document.getElementById("guaranteeDirectorSignatureCanvas");
    this.titleEl = document.getElementById("guaranteeDirectorSignatureModalTitle");
    this.clearBtn = document.getElementById("guaranteeDirectorSignatureClearBtn");
    this.saveBtn = document.getElementById("guaranteeDirectorSignatureSaveBtn");
    this.activeIndex = null;
    this.hasStroke = false;
    this.isDrawing = false;
    this.ctx = this.canvas ? this.canvas.getContext("2d") : null;
    this.onSave = null;
    this.bound = false;
  }

  GuaranteeDirectorSignatureModal.prototype.ensureCanvasReady = function ensureCanvasReady() {
    if (!this.canvas || !this.ctx) return;
    const ratio = window.devicePixelRatio || 1;
    const bounds = this.canvas.getBoundingClientRect();
    const displayWidth = Math.floor(bounds.width) || 560;
    const displayHeight = Math.floor(bounds.height) || 180;
    const targetWidth = Math.floor(displayWidth * ratio);
    const targetHeight = Math.floor(displayHeight * ratio);
    if (this.canvas.width !== targetWidth || this.canvas.height !== targetHeight) {
      this.canvas.width = targetWidth;
      this.canvas.height = targetHeight;
    }
    this.ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    this.ctx.lineCap = "round";
    this.ctx.lineJoin = "round";
    this.ctx.strokeStyle = "#1b2e45";
    this.ctx.lineWidth = 1.1;
  };

  GuaranteeDirectorSignatureModal.prototype.clearCanvas = function clearCanvas() {
    if (!this.canvas || !this.ctx) return;
    this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    this.hasStroke = false;
  };

  GuaranteeDirectorSignatureModal.prototype.loadSignature = function loadSignature(dataUrl) {
    if (!this.canvas || !this.ctx || !dataUrl) {
      this.clearCanvas();
      return;
    }
    const image = new Image();
    image.onload = () => {
      this.ensureCanvasReady();
      const bounds = this.canvas.getBoundingClientRect();
      const displayWidth = Math.floor(bounds.width) || 560;
      const displayHeight = Math.floor(bounds.height) || 180;
      this.ctx.clearRect(0, 0, displayWidth, displayHeight);
      this.ctx.drawImage(image, 0, 0, displayWidth, displayHeight);
      this.hasStroke = true;
    };
    image.onerror = () => {
      this.clearCanvas();
    };
    image.src = dataUrl;
  };

  GuaranteeDirectorSignatureModal.prototype.open = function open(index, existingData, onSave, label) {
    if (!this.modal || !this.canvas) return;
    this.activeIndex = index;
    this.onSave = onSave;
    this.hasStroke = Boolean(existingData);
    if (this.titleEl) {
      this.titleEl.textContent = `${label || `Director ${index}`} — Sign Online`;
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

  GuaranteeDirectorSignatureModal.prototype.close = function close() {
    if (!this.modal) return;
    this.modal.classList.remove("open");
    this.modal.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
    this.activeIndex = null;
    this.onSave = null;
    this.isDrawing = false;
  };

  GuaranteeDirectorSignatureModal.prototype.bind = function bind() {
    if (!this.modal || !this.canvas || !this.ctx || this.bound) return;
    this.bound = true;

    this.modal.querySelectorAll("[data-guarantee-director-signature-close]").forEach((button) => {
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

    const getPoint = (event) => ({
      x: typeof event.offsetX === "number" ? event.offsetX : 0,
      y: typeof event.offsetY === "number" ? event.offsetY : 0,
    });

    this.canvas.addEventListener("pointerdown", (event) => {
      if (event.pointerType === "mouse" && event.button !== 0) return;
      event.preventDefault();
      this.ensureCanvasReady();
      this.canvas.setPointerCapture(event.pointerId);
      const point = getPoint(event);
      this.isDrawing = true;
      this.ctx.beginPath();
      this.ctx.moveTo(point.x, point.y);
    });

    this.canvas.addEventListener("pointermove", (event) => {
      if (!this.isDrawing) return;
      event.preventDefault();
      const point = getPoint(event);
      this.ctx.lineTo(point.x, point.y);
      this.ctx.stroke();
      this.hasStroke = true;
    });

    const stopDrawing = (event) => {
      if (!this.isDrawing) return;
      event.preventDefault();
      this.isDrawing = false;
      this.hasStroke = true;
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

  // Re-rendering a director block (add/remove) replaces the <input type="file">
  // with a brand-new element, which silently drops whatever the user had
  // selected — browsers give no way to move a FileList onto a different input.
  // DataTransfer lets us carry the actual File object across that rebuild, the
  // same way signatureStore carries signature data URLs across it.
  function applyFileToInput(input, file) {
    if (!input || !file) return;
    try {
      const dataTransfer = new DataTransfer();
      dataTransfer.items.add(file);
      input.files = dataTransfer.files;
      const fileNameEl = document.querySelector(`[data-file-name-for="${input.id}"]`);
      if (fileNameEl) fileNameEl.textContent = file.name || "1 file selected";
    } catch (error) {
      // DataTransfer construction can fail in older browsers — the user just
      // has to re-pick the file for this director, same as before this fix.
    }
  }

  function GuaranteeDirectorsManager(root, draftData, existingDocs) {
    this.root = root;
    this.draftData = draftData || {};
    this.existingDocs = existingDocs || {};
    this.listEl = root.querySelector("#guaranteeDirectorsList");
    this.countInput = root.querySelector("#g3b_directors_count");
    this.addBtn = root.querySelector("#addGuaranteeDirectorBtn");
    this.directorCount = detectDirectorCount(this.draftData);
    this.signatureStore = {};
    this.signatureModal = new GuaranteeDirectorSignatureModal();
    this.secretaryEl = root.querySelector("#guaranteeSecretarySection");
    this.secretarySignature = "";
  }

  GuaranteeDirectorsManager.prototype.captureSignatureStore = function captureSignatureStore() {
    const store = {};
    for (let index = 1; index <= this.directorCount; index += 1) {
      const hidden = document.getElementById(directorFieldName(index, "signature_data"));
      const draftValue = this.draftData[directorFieldName(index, "signature_data")];
      const value = hidden ? hidden.value : this.signatureStore[index] || draftValue || "";
      if (value) store[index] = value;
    }
    return store;
  };

  GuaranteeDirectorsManager.prototype.updateSignaturePreview = function updateSignaturePreview(index, value) {
    const preview = document.querySelector(`[data-guarantee-signature-preview-for="${index}"]`);
    if (!preview) return;
    if (value) {
      preview.src = value;
      preview.hidden = false;
    } else {
      preview.removeAttribute("src");
      preview.hidden = true;
    }
  };

  GuaranteeDirectorsManager.prototype.applySignatureStore = function applySignatureStore(store) {
    Object.entries(store || {}).forEach(([index, value]) => {
      const hidden = document.getElementById(directorFieldName(Number(index), "signature_data"));
      const status = document.querySelector(`[data-guarantee-signature-status-for="${index}"]`);
      if (hidden) {
        hidden.value = value;
      }
      if (status) {
        status.textContent = value ? "Signature saved" : "Signature required";
        status.classList.toggle("is-complete", Boolean(value));
      }
      this.updateSignaturePreview(Number(index), value);
      this.signatureStore[index] = value;
    });
  };

  GuaranteeDirectorsManager.prototype.updateSignatureStatus = function updateSignatureStatus(index, value) {
    const hidden = document.getElementById(directorFieldName(index, "signature_data"));
    const status = document.querySelector(`[data-guarantee-signature-status-for="${index}"]`);
    if (hidden) {
      hidden.value = value || "";
      dispatchSignaturePersist(hidden);
    }
    if (status) {
      status.textContent = value ? "Signature saved" : "Signature required";
      status.classList.toggle("is-complete", Boolean(value));
    }
    this.updateSignaturePreview(index, value);
    this.signatureStore[index] = value || "";
  };

  GuaranteeDirectorsManager.prototype.syncSignaturesFromForm = function syncSignaturesFromForm() {
    const store = {};
    for (let index = 1; index <= this.directorCount; index += 1) {
      const hidden = document.getElementById(directorFieldName(index, "signature_data"));
      const draftValue = this.draftData[directorFieldName(index, "signature_data")];
      const value = (hidden && hidden.value) || draftValue || this.signatureStore[index] || "";
      if (value) store[index] = value;
    }
    this.applySignatureStore(store);
  };

  GuaranteeDirectorsManager.prototype.captureFileStore = function captureFileStore() {
    const store = {};
    for (let index = 1; index <= this.directorCount; index += 1) {
      const front = document.getElementById(`g3b_director${index}_ghana_card_front`);
      const back = document.getElementById(`g3b_director${index}_ghana_card_back`);
      const frontFile = front && front.files && front.files[0] ? front.files[0] : null;
      const backFile = back && back.files && back.files[0] ? back.files[0] : null;
      if (frontFile || backFile) {
        store[index] = { front: frontFile, back: backFile };
      }
    }
    return store;
  };

  GuaranteeDirectorsManager.prototype.applyFileStore = function applyFileStore(store) {
    Object.entries(store || {}).forEach(([index, files]) => {
      if (!files) return;
      applyFileToInput(document.getElementById(`g3b_director${index}_ghana_card_front`), files.front);
      applyFileToInput(document.getElementById(`g3b_director${index}_ghana_card_back`), files.back);
    });
  };

  GuaranteeDirectorsManager.prototype.bindFileInputs = function bindFileInputs(scope) {
    (scope || document).querySelectorAll(".form3-doc-input").forEach((fileInput) => {
      if (fileInput.dataset.fileBound === "true") return;
      fileInput.dataset.fileBound = "true";
      fileInput.addEventListener("change", () => {
        const fileNameEl = document.querySelector(`[data-file-name-for="${fileInput.id}"]`);
        if (!fileNameEl) return;
        const firstFile = fileInput.files && fileInput.files[0] ? fileInput.files[0].name : "";
        fileNameEl.textContent = firstFile || "No file selected";
      });
    });
  };

  GuaranteeDirectorsManager.prototype.refreshSmartRegionSelects = function refreshSmartRegionSelects(scope) {
    if (typeof window.initSmartRegionSelects === "function") {
      window.initSmartRegionSelects(scope || this.listEl);
    }
  };

  GuaranteeDirectorsManager.prototype.updateSecretarySignaturePreview = function updateSecretarySignaturePreview(value) {
    const preview = document.querySelector("[data-guarantee-secretary-signature-preview]");
    if (!preview) return;
    if (value) {
      preview.src = value;
      preview.hidden = false;
    } else {
      preview.removeAttribute("src");
      preview.hidden = true;
    }
  };

  GuaranteeDirectorsManager.prototype.updateSecretarySignatureStatus = function updateSecretarySignatureStatus(value) {
    const hidden = document.getElementById(secretaryFieldName("signature_data"));
    const status = document.querySelector("[data-guarantee-secretary-signature-status]");
    if (hidden) {
      hidden.value = value || "";
      dispatchSignaturePersist(hidden);
    }
    if (status) {
      status.textContent = value ? "Signature saved" : "Signature required";
      status.classList.toggle("is-complete", Boolean(value));
    }
    this.updateSecretarySignaturePreview(value);
    this.secretarySignature = value || "";
  };

  GuaranteeDirectorsManager.prototype.renderSecretary = function renderSecretary() {
    if (!this.secretaryEl) return;
    const preserved = readSecretaryValues(this.root, this.draftData);
    const hidden = document.getElementById(secretaryFieldName("signature_data"));
    const draftSignature = this.draftData[secretaryFieldName("signature_data")];
    const signatureData = (hidden && hidden.value) || this.secretarySignature || draftSignature || "";

    this.secretaryEl.innerHTML = buildSecretaryBlock(preserved, {
      signatureData,
      existingDocs: this.existingDocs,
    });

    this.bindFileInputs(this.secretaryEl);
    this.updateSecretarySignatureStatus(signatureData);
    this.refreshSmartRegionSelects(this.secretaryEl);
  };

  GuaranteeDirectorsManager.prototype.bindSecretaryEvents = function bindSecretaryEvents() {
    if (!this.secretaryEl) return;
    this.secretaryEl.addEventListener("click", (event) => {
      const signButton = event.target.closest("[data-open-guarantee-secretary-signature]");
      if (!signButton) return;
      const hidden = document.getElementById(secretaryFieldName("signature_data"));
      this.signatureModal.open(
        "secretary",
        hidden ? hidden.value : "",
        (_savedIndex, dataUrl) => this.updateSecretarySignatureStatus(dataUrl),
        "Secretary"
      );
    });
  };

  GuaranteeDirectorsManager.prototype.validateSecretary = function validateSecretary() {
    if (!this.secretaryEl) return true;
    const firstName = this.root.querySelector(`[name="${secretaryFieldName("first_name")}"]`);
    const lastName = this.root.querySelector(`[name="${secretaryFieldName("last_name")}"]`);
    if (!firstName || !firstName.value.trim() || !lastName || !lastName.value.trim()) {
      window.form3Alert("Secretary: first name and last name are required.");
      if (firstName && !firstName.value.trim()) firstName.focus();
      else if (lastName) lastName.focus();
      return false;
    }

    const hidden = document.getElementById(secretaryFieldName("signature_data"));
    const signatureValue = hidden ? hidden.value.trim() : "";
    if (!signatureValue || !signatureValue.startsWith("data:image/png;base64,") || signatureValue.length < 120) {
      window.form3Alert("Secretary: online signature is required.");
      const button = this.secretaryEl.querySelector("[data-open-guarantee-secretary-signature]");
      if (button) button.focus();
      return false;
    }

    const frontKey = "g3b_secretary_ghana_card_front";
    const backKey = "g3b_secretary_ghana_card_back";
    if (!this.hasUploadedOrExisting(frontKey)) {
      window.form3Alert("Secretary: Ghana Card (Front) is required.");
      const input = document.getElementById(frontKey);
      if (input) input.focus();
      return false;
    }
    if (!this.hasUploadedOrExisting(backKey)) {
      window.form3Alert("Secretary: Ghana Card (Back) is required.");
      const input = document.getElementById(backKey);
      if (input) input.focus();
      return false;
    }
    return true;
  };

  GuaranteeDirectorsManager.prototype.renderDirectors = function renderDirectors(signatureStore, fileStore) {
    if (!this.listEl) return;
    const store = signatureStore || this.captureSignatureStore();
    const files = fileStore || {};
    const preserved = [];
    for (let i = 1; i <= this.directorCount; i += 1) {
      preserved.push(readDirectorValues(this.root, i, this.draftData));
    }

    this.listEl.innerHTML = "";
    for (let i = 1; i <= this.directorCount; i += 1) {
      const html = buildDirectorBlock(i, preserved[i - 1], {
        canRemove: i > MIN_DIRECTORS,
        signatureData: store[i] || "",
        existingDocs: this.existingDocs,
      });
      this.listEl.insertAdjacentHTML("beforeend", html);
    }

    if (this.countInput) {
      this.countInput.value = String(this.directorCount);
    }
    this.applySignatureStore(store);
    this.bindFileInputs(this.listEl);
    this.applyFileStore(files);
    this.refreshSmartRegionSelects();
  };

  GuaranteeDirectorsManager.prototype.addDirector = function addDirector() {
    if (this.directorCount >= MAX_DIRECTORS) {
      window.form3Alert(`You can add up to ${MAX_DIRECTORS} directors.`);
      return;
    }
    const store = this.captureSignatureStore();
    const files = this.captureFileStore();
    this.directorCount += 1;
    this.renderDirectors(store, files);
    const newBlock = this.listEl.querySelector(`[data-guarantee-director-index="${this.directorCount}"]`);
    if (newBlock) {
      const firstInput = newBlock.querySelector("input, select, textarea");
      if (firstInput) firstInput.focus();
    }
  };

  GuaranteeDirectorsManager.prototype.removeDirector = function removeDirector(index) {
    if (this.directorCount <= MIN_DIRECTORS || index <= 0) return;
    const store = this.captureSignatureStore();
    const files = this.captureFileStore();
    const remainingValues = [];
    const remainingSignatures = {};
    const remainingFiles = {};
    let nextIndex = 1;
    for (let oldIndex = 1; oldIndex <= this.directorCount; oldIndex += 1) {
      if (oldIndex === index) continue;
      remainingValues.push(readDirectorValues(this.root, oldIndex, {}));
      if (store[oldIndex]) remainingSignatures[nextIndex] = store[oldIndex];
      if (files[oldIndex]) remainingFiles[nextIndex] = files[oldIndex];
      nextIndex += 1;
    }
    this.directorCount = Math.max(remainingValues.length, MIN_DIRECTORS);
    this.listEl.innerHTML = "";
    for (let i = 0; i < this.directorCount; i += 1) {
      const html = buildDirectorBlock(i + 1, remainingValues[i] || {}, {
        canRemove: i + 1 > MIN_DIRECTORS,
        signatureData: remainingSignatures[i + 1] || "",
        existingDocs: this.existingDocs,
      });
      this.listEl.insertAdjacentHTML("beforeend", html);
    }
    if (this.countInput) {
      this.countInput.value = String(this.directorCount);
    }
    this.applySignatureStore(remainingSignatures);
    this.bindFileInputs(this.listEl);
    this.applyFileStore(remainingFiles);
    this.refreshSmartRegionSelects();
  };

  GuaranteeDirectorsManager.prototype.hasUploadedOrExisting = function hasUploadedOrExisting(key) {
    const input = document.getElementById(key);
    if (input && input.files && input.files.length) return true;
    return Boolean(this.existingDocs[key]);
  };

  GuaranteeDirectorsManager.prototype.validateDocuments = function validateDocuments() {
    for (let index = 1; index <= this.directorCount; index += 1) {
      const frontKey = `g3b_director${index}_ghana_card_front`;
      const backKey = `g3b_director${index}_ghana_card_back`;
      if (!this.hasUploadedOrExisting(frontKey)) {
        window.form3Alert(`Director ${index}: Ghana Card (Front) is required.`);
        const input = document.getElementById(frontKey);
        if (input) input.focus();
        return false;
      }
      if (!this.hasUploadedOrExisting(backKey)) {
        window.form3Alert(`Director ${index}: Ghana Card (Back) is required.`);
        const input = document.getElementById(backKey);
        if (input) input.focus();
        return false;
      }
    }
    return true;
  };

  GuaranteeDirectorsManager.prototype.validateSignatures = function validateSignatures() {
    for (let index = 1; index <= this.directorCount; index += 1) {
      const hidden = document.getElementById(directorFieldName(index, "signature_data"));
      const value = hidden ? hidden.value.trim() : "";
      if (!value || !value.startsWith("data:image/png;base64,") || value.length < 120) {
        window.form3Alert(`Director ${index}: online signature is required.`);
        const button = this.root.querySelector(`[data-open-guarantee-director-signature="${index}"]`);
        if (button) button.focus();
        return false;
      }
    }
    return true;
  };

  GuaranteeDirectorsManager.prototype.validate = function validate() {
    const blocks = this.listEl ? this.listEl.querySelectorAll(".form3-director-block") : [];
    if (blocks.length < MIN_DIRECTORS) {
      window.form3Alert(`At least ${MIN_DIRECTORS} directors are required.`);
      return false;
    }

    let hasResidentDirector = false;
    for (let i = 0; i < blocks.length; i += 1) {
      const index = i + 1;
      const firstName = this.root.querySelector(`[name="g3b_director${index}_first_name"]`);
      const lastName = this.root.querySelector(`[name="g3b_director${index}_last_name"]`);
      const resident = this.root.querySelector(`[name="g3b_director${index}_resident"]`);
      if (!firstName || !firstName.value.trim() || !lastName || !lastName.value.trim()) {
        window.form3Alert(`Director ${index}: first name and last name are required.`);
        if (firstName && !firstName.value.trim()) firstName.focus();
        else if (lastName) lastName.focus();
        return false;
      }
      if (resident && resident.value === "Yes") hasResidentDirector = true;
    }

    if (!hasResidentDirector) {
      window.form3Alert("At least one director must be resident in Ghana.");
      return false;
    }

    if (!this.validateSignatures()) return false;
    if (!this.validateDocuments()) return false;
    if (!this.validateSecretary()) return false;
    return true;
  };

  GuaranteeDirectorsManager.prototype.bindEvents = function bindEvents() {
    if (this.addBtn) {
      this.addBtn.addEventListener("click", () => this.addDirector());
    }
    if (this.listEl) {
      this.listEl.addEventListener("click", (event) => {
        const removeButton = event.target.closest("[data-remove-guarantee-director]");
        if (removeButton) {
          const index = Number(removeButton.getAttribute("data-remove-guarantee-director"));
          if (index) this.removeDirector(index);
          return;
        }
        const signButton = event.target.closest("[data-open-guarantee-director-signature]");
        if (signButton) {
          const index = Number(signButton.getAttribute("data-open-guarantee-director-signature"));
          if (!index) return;
          const hidden = document.getElementById(directorFieldName(index, "signature_data"));
          this.signatureModal.open(index, hidden ? hidden.value : "", (savedIndex, dataUrl) => {
            this.updateSignatureStatus(savedIndex, dataUrl);
          });
        }
      });
    }
    this.bindSecretaryEvents();
    this.signatureModal.bind();
  };

  GuaranteeDirectorsManager.prototype.init = function init() {
    if (!this.listEl) return;
    const initialStore = {};
    for (let index = 1; index <= this.directorCount; index += 1) {
      const draftValue = this.draftData[directorFieldName(index, "signature_data")];
      if (draftValue) initialStore[index] = draftValue;
    }
    this.renderDirectors(initialStore);
    this.renderSecretary();
    this.bindEvents();
    this.syncSignaturesFromForm();
  };

  let managerInstance = null;

  window.initGuaranteeDirectorsForm = function initGuaranteeDirectorsForm(draftData, existingDocs) {
    const section = document.getElementById("guaranteeDirectorsSection");
    if (!section) return null;
    managerInstance = new GuaranteeDirectorsManager(section, draftData, existingDocs);
    managerInstance.init();
    return managerInstance;
  };

  window.validateGuaranteeDirectors = function validateGuaranteeDirectors() {
    if (!managerInstance) return true;
    return managerInstance.validate();
  };
})();
