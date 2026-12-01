(function (global) {
  const MIN_PARTNERS = 2;
  const MAX_PARTNERS = 20;
  const TITLES = ["Mr", "Mrs", "Miss", "Ms", "Dr"];

  function partnerFieldName(index, field) {
    return `part_partner${index}_${field}`;
  }

  function partnerDocKey(index, side) {
    return `part_partner${index}_ghana_card_${side}`;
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

  function buildPartnerDocGroup(index, existingDocs) {
    const frontKey = partnerDocKey(index, "front");
    const backKey = partnerDocKey(index, "back");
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
      <article class="form3-director-doc-group" data-partner-doc-index="${index}">
        <h5 class="form3-director-doc-title">Partner ${index} — Ghana Card</h5>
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

  function readPartnerSignatureValue(root, index, draftData) {
    const name = partnerFieldName(index, "signature_data");
    const node = root.querySelector(`[name="${name}"]`) || document.getElementById(name);
    if (node && node.value) return node.value;
    if (draftData && Object.prototype.hasOwnProperty.call(draftData, name)) {
      return draftData[name];
    }
    return "";
  }

  function buildPartnerBlock(index, values, options) {
    const canRemove = options.canRemove;
    const v = values || {};
    const signatureProvided = Boolean(v.signature_data);
    const removeBtn = canRemove
      ? `<button type="button" class="form3-inline-remove-btn" data-remove-partner="${index}" aria-label="Remove partner ${index}">Remove</button>`
      : "";

    return `
      <div class="form3-block form3-partner-block" data-partner-index="${index}">
        <div class="form3-director-head">
          <h5>Partner ${index}</h5>
          ${removeBtn}
        </div>
        <div class="form3-grid three-col">
          <label>*Ghana Card Number <input name="${partnerFieldName(index, "ghana_card")}" value="${escapeAttr(v.ghana_card)}" required /></label>
          <label>Title
            <select name="${partnerFieldName(index, "title")}">${buildTitleOptions(v.title || "Mr")}</select>
          </label>
          <label>*First Name <input name="${partnerFieldName(index, "first_name")}" value="${escapeAttr(v.first_name)}" required /></label>
          <label>Middle Name <input name="${partnerFieldName(index, "middle_name")}" value="${escapeAttr(v.middle_name)}" /></label>
          <label>*Last Name <input name="${partnerFieldName(index, "last_name")}" value="${escapeAttr(v.last_name)}" required /></label>
          <label>*Gender
            <select name="${partnerFieldName(index, "gender")}" required>
              <option value="">Select gender</option>
              <option${v.gender === "Male" ? " selected" : ""}>Male</option>
              <option${v.gender === "Female" ? " selected" : ""}>Female</option>
            </select>
          </label>
          <label>*Date of Birth <input type="date" name="${partnerFieldName(index, "dob")}" value="${escapeAttr(v.dob)}" required /></label>
          <label>*Nationality
            <select name="${partnerFieldName(index, "nationality")}" data-nationality-select data-nationality-default="Ghanaian" data-nationality-value="${escapeAttr(v.nationality || "Ghanaian")}" required>
              <option value="">Loading nationalities...</option>
            </select>
          </label>
          <label>*Occupation <input name="${partnerFieldName(index, "occupation")}" value="${escapeAttr(v.occupation)}" required /></label>
          <label>*House Number <input name="${partnerFieldName(index, "house")}" value="${escapeAttr(v.house)}" required /></label>
          <label>*City <input name="${partnerFieldName(index, "city")}" value="${escapeAttr(v.city)}" required /></label>
          <label>*Region
            <select name="${partnerFieldName(index, "region")}" id="${partnerFieldName(index, "region")}" data-smart-region data-district-target="${partnerFieldName(index, "district")}" data-region-value="${escapeAttr(v.region)}" required>
              <option value="">Select region</option>
            </select>
          </label>
          <label>*District
            <select name="${partnerFieldName(index, "district")}" id="${partnerFieldName(index, "district")}" data-district-value="${escapeAttr(v.district)}" required>
              <option value="">Select district</option>
            </select>
          </label>
          <label>*Mobile No 1 <input name="${partnerFieldName(index, "mobile_1")}" value="${escapeAttr(v.mobile_1)}" required /></label>
          <label>*Email Address <input type="email" name="${partnerFieldName(index, "email")}" value="${escapeAttr(v.email)}" required /></label>
        </div>
        <div class="form3-director-signature-row">
          <input type="hidden" name="${partnerFieldName(index, "signature_data")}" id="${partnerFieldName(index, "signature_data")}" value="${escapeAttr(v.signature_data)}" data-progress-track />
          <button type="button" class="btn btn-gray form3-director-sign-btn" data-open-partner-signature="${index}">Sign Online</button>
          <img class="form3-director-sign-preview" data-partner-signature-preview-for="${index}" alt="" hidden />
          <span class="form3-director-sign-status${signatureProvided ? " is-complete" : ""}" data-partner-signature-status-for="${index}">
            ${signatureProvided ? "Signature saved" : "Signature required"}
          </span>
        </div>
      </div>
    `;
  }

  function readPartnerValues(root, index, draftData) {
    const prefix = `part_partner${index}_`;
    const fields = [
      "ghana_card",
      "title",
      "first_name",
      "middle_name",
      "last_name",
      "gender",
      "dob",
      "nationality",
      "occupation",
      "house",
      "city",
      "region",
      "district",
      "mobile_1",
      "email",
    ];
    const values = {};
    fields.forEach((field) => {
      const name = `${prefix}${field}`;
      const node = root.querySelector(`[name="${name}"]`);
      if (node) {
        values[field] = node.value;
      } else if (draftData && Object.prototype.hasOwnProperty.call(draftData, name)) {
        values[field] = draftData[name];
      }
    });
    return values;
  }

  function detectPartnerCount(draftData) {
    let count = Number((draftData && draftData.part_partners_count) || 0);
    if (!Number.isFinite(count) || count < MIN_PARTNERS) {
      count = MIN_PARTNERS;
    }
    if (draftData && typeof draftData === "object") {
      Object.keys(draftData).forEach((key) => {
        const match = /^part_partner(\d+)_/.exec(key);
        if (match) {
          count = Math.max(count, Number(match[1]) || 0);
        }
      });
    }
    return Math.min(Math.max(count, MIN_PARTNERS), MAX_PARTNERS);
  }

  function bindFileInputs(scope, existingDocs) {
    (scope || document).querySelectorAll(".form3-doc-input").forEach((fileInput) => {
      if (fileInput.dataset.fileBound === "true") return;
      fileInput.dataset.fileBound = "true";
      fileInput.addEventListener("change", () => {
        const fileNameEl = document.querySelector(`[data-file-name-for="${fileInput.id}"]`);
        if (!fileNameEl) return;
        const firstFile = fileInput.files && fileInput.files[0] ? fileInput.files[0].name : "";
        fileNameEl.textContent = firstFile || "No file selected";
      });

      const existingDoc = existingDocs && existingDocs[fileInput.name];
      if (existingDoc) {
        fileInput.required = false;
        const fileNameEl = document.querySelector(`[data-file-name-for="${fileInput.id}"]`);
        if (fileNameEl) {
          fileNameEl.textContent = `Current file: ${existingDoc.file_name || "Uploaded file"} (choose new file to replace)`;
        }
      }
    });
  }

  function initPartnershipPartnersForm(draftData, existingDocsData) {
    const root = document.querySelector("[data-partnership-partners]");
    const docsRoot = document.querySelector("[data-partnership-partner-docs]");
    const addBtn = document.querySelector("[data-add-partner]");
    const countInput = document.getElementById("part_partners_count");
    if (!root) return;

    let partnerCount = detectPartnerCount(draftData || {});
    const existingDocs = existingDocsData || {};

    function syncCountInput() {
      if (countInput) countInput.value = String(partnerCount);
    }

    function refreshNationalitySelects() {
      if (typeof global.populateNationalitySelects === "function") {
        global.populateNationalitySelects(root);
      }
    }

    function refreshSmartRegionSelects() {
      if (typeof global.initSmartRegionSelects === "function") {
        global.initSmartRegionSelects(root);
      }
    }

    function renderPartnerDocs() {
      if (!docsRoot) return;
      const groups = [];
      for (let index = 1; index <= partnerCount; index += 1) {
        groups.push(buildPartnerDocGroup(index, existingDocs));
      }
      docsRoot.innerHTML = groups.join("");
      bindFileInputs(docsRoot, existingDocs);
    }

    function renderPartners() {
      const blocks = [];
      for (let index = 1; index <= partnerCount; index += 1) {
        const values = readPartnerValues(root, index, draftData);
        values.signature_data = readPartnerSignatureValue(root, index, draftData);
        blocks.push(
          buildPartnerBlock(index, values, {
            canRemove: partnerCount > MIN_PARTNERS,
          })
        );
      }
      root.innerHTML = blocks.join("");
      syncCountInput();
      refreshNationalitySelects();
      refreshSmartRegionSelects();
      renderPartnerDocs();
      document.dispatchEvent(
        new CustomEvent("partnership-partners-rendered", {
          detail: { root },
        })
      );
    }

    root.addEventListener("click", (event) => {
      const removeBtn = event.target.closest("[data-remove-partner]");
      if (!removeBtn) return;
      if (partnerCount <= MIN_PARTNERS) return;
      const removeIndex = Number(removeBtn.getAttribute("data-remove-partner") || "0");
      if (!removeIndex) return;

      const preserved = [];
      const preservedSignatures = [];
      for (let index = 1; index <= partnerCount; index += 1) {
        if (index !== removeIndex) {
          preserved.push(readPartnerValues(root, index, draftData));
          preservedSignatures.push(readPartnerSignatureValue(root, index, draftData));
        }
      }
      partnerCount -= 1;
      draftData = draftData || {};
      for (let index = 1; index <= MAX_PARTNERS; index += 1) {
        [
          "ghana_card",
          "title",
          "first_name",
          "middle_name",
          "last_name",
          "gender",
          "dob",
          "nationality",
          "occupation",
          "house",
          "city",
          "region",
          "district",
          "mobile_1",
          "email",
        ].forEach((field) => {
          delete draftData[partnerFieldName(index, field)];
        });
        delete draftData[partnerFieldName(index, "signature_data")];
      }
      preserved.forEach((values, offset) => {
        const index = offset + 1;
        Object.entries(values).forEach(([field, value]) => {
          draftData[partnerFieldName(index, field)] = value;
        });
        draftData[partnerFieldName(index, "signature_data")] = preservedSignatures[offset] || "";
      });
      renderPartners();
    });

    if (addBtn) {
      addBtn.addEventListener("click", () => {
        if (partnerCount >= MAX_PARTNERS) {
          window.form3Alert(`You can add up to ${MAX_PARTNERS} partners.`);
          return;
        }
        partnerCount += 1;
        renderPartners();
        const newBlock = root.querySelector(`[data-partner-index="${partnerCount}"]`);
        if (newBlock) {
          const firstInput = newBlock.querySelector("input, select, textarea");
          if (firstInput) firstInput.focus();
        }
      });
    }

    renderPartners();
  }

  global.initPartnershipPartnersForm = initPartnershipPartnersForm;
})(window);
