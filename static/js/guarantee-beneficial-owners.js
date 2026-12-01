(function () {
  const MIN_OWNERS = 1;
  const MAX_OWNERS = 20;
  const NATURE_OF_CONTROL_OPTIONS = [
    "Direct shareholding of 25% or more",
    "Indirect shareholding of 25% or more",
    "Voting rights of 25% or more",
    "Right to appoint or remove a majority of directors",
    "Otherwise exercises significant influence or control",
  ];

  function ownerFieldName(index, field) {
    return `g3b_bo${index}_${field}`;
  }

  function escapeAttr(value) {
    return String(value == null ? "" : value)
      .replace(/&/g, "&amp;")
      .replace(/"/g, "&quot;")
      .replace(/</g, "&lt;");
  }

  function parsePercentValue(raw) {
    const value = String(raw || "").trim();
    if (!value) return null;
    const num = Number(value);
    if (!Number.isFinite(num) || num < 0 || num > 100) return null;
    return num;
  }

  function buildNatureOfControlOptions(selected) {
    const options = ['<option value="">Select nature of control</option>'];
    NATURE_OF_CONTROL_OPTIONS.forEach((option) => {
      const isSelected = option === selected ? " selected" : "";
      options.push(`<option${isSelected}>${option}</option>`);
    });
    return options.join("");
  }

  function buildOwnerBlock(index, values, options) {
    const v = values || {};
    const isPrimary = index === 1;
    const requiredAttr = isPrimary ? " required" : "";
    const removeBtn = options.canRemove
      ? `<button type="button" class="form3-inline-remove-btn" data-remove-beneficial-owner="${index}" aria-label="Remove beneficial owner ${index}">Remove</button>`
      : "";

    return `
      <div class="form3-block form3-beneficial-owner-block" data-beneficial-owner-index="${index}">
        <div class="form3-director-head">
          <h5>Beneficial Owner ${index}</h5>
          ${removeBtn}
        </div>
        <p class="form3-subtitle">Name</p>
        <div class="form3-grid three-col">
          <label>*First Name <input name="${ownerFieldName(index, "first_name")}" value="${escapeAttr(v.first_name)}"${requiredAttr} /></label>
          <label>Middle Name <input name="${ownerFieldName(index, "middle_name")}" value="${escapeAttr(v.middle_name)}" /></label>
          <label>*Last Name <input name="${ownerFieldName(index, "last_name")}" value="${escapeAttr(v.last_name)}"${requiredAttr} /></label>
        </div>
        <p class="form3-subtitle">Identification &amp; Control</p>
        <div class="form3-grid three-col">
          <label>*Ghana Card Number <input name="${ownerFieldName(index, "ghana_card")}" placeholder="GHA-XXXXXXXXX-X" value="${escapeAttr(v.ghana_card)}"${requiredAttr} /></label>
          <label>*Ownership / Voting Interest (%)
            <input type="number" name="${ownerFieldName(index, "ownership_percentage")}" class="form3-bo-ownership-percentage" min="0" max="100" step="0.01" inputmode="decimal" value="${escapeAttr(v.ownership_percentage)}"${requiredAttr} />
          </label>
          <label>*Nature of Control
            <select name="${ownerFieldName(index, "nature_of_control")}"${requiredAttr}>${buildNatureOfControlOptions(v.nature_of_control)}</select>
          </label>
        </div>
        <p class="form3-subtitle">Contact</p>
        <div class="form3-grid two-col">
          <label>*E-mail Address <input type="email" name="${ownerFieldName(index, "email")}" value="${escapeAttr(v.email)}"${requiredAttr} /></label>
          <label>*Phone No. <input name="${ownerFieldName(index, "phone")}" value="${escapeAttr(v.phone)}"${requiredAttr} /></label>
          <label class="form3-full-width">*Address <textarea name="${ownerFieldName(index, "address")}" rows="3"${requiredAttr}>${escapeAttr(v.address)}</textarea></label>
        </div>
      </div>
    `;
  }

  function readOwnerValues(root, index, draftData) {
    const prefix = `g3b_bo${index}_`;
    const values = {};
    ["first_name", "middle_name", "last_name", "ghana_card", "ownership_percentage", "nature_of_control", "email", "phone", "address"].forEach((field) => {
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

  function detectOwnerCount(draftData) {
    let count = Number((draftData && draftData.g3b_beneficial_owners_count) || 0);
    if (!Number.isFinite(count) || count < MIN_OWNERS) {
      count = MIN_OWNERS;
    }
    if (draftData && typeof draftData === "object") {
      Object.keys(draftData).forEach((key) => {
        const match = /^g3b_bo(\d+)_/.exec(key);
        if (match) {
          count = Math.max(count, Number(match[1]) || 0);
        }
      });
    }
    return Math.min(Math.max(count, MIN_OWNERS), MAX_OWNERS);
  }

  function GuaranteeBeneficialOwnersManager(root, draftData) {
    this.root = root;
    this.draftData = draftData || {};
    this.listEl = root.querySelector("#guaranteeBeneficialOwnersList");
    this.countInput = root.querySelector("#g3b_beneficial_owners_count");
    this.addBtn = root.querySelector("#addGuaranteeBeneficialOwnerBtn");
    this.ownerCount = detectOwnerCount(this.draftData);
  }

  GuaranteeBeneficialOwnersManager.prototype.setBlockRequired = function setBlockRequired(index, required) {
    const block = this.listEl.querySelector(`[data-beneficial-owner-index="${index}"]`);
    if (!block) return;
    block.querySelectorAll("input, select, textarea").forEach((field) => {
      if (field.name && field.name.endsWith("_middle_name")) return;
      field.required = required;
    });
  };

  GuaranteeBeneficialOwnersManager.prototype.renderOwners = function renderOwners() {
    if (!this.listEl) return;
    const preserved = [];
    for (let i = 1; i <= this.ownerCount; i += 1) {
      preserved.push(readOwnerValues(this.root, i, this.draftData));
    }

    this.listEl.innerHTML = "";
    for (let i = 1; i <= this.ownerCount; i += 1) {
      this.listEl.insertAdjacentHTML(
        "beforeend",
        buildOwnerBlock(i, preserved[i - 1], { canRemove: i > MIN_OWNERS })
      );
      this.setBlockRequired(i, true);
    }

    if (this.countInput) {
      this.countInput.value = String(this.ownerCount);
    }
  };

  GuaranteeBeneficialOwnersManager.prototype.addOwner = function addOwner() {
    if (this.ownerCount >= MAX_OWNERS) {
      window.form3Alert(`You can add up to ${MAX_OWNERS} beneficial owners.`);
      return;
    }
    this.ownerCount += 1;
    this.renderOwners();
    const newBlock = this.listEl.querySelector(`[data-beneficial-owner-index="${this.ownerCount}"]`);
    if (newBlock) {
      const firstInput = newBlock.querySelector("input, select, textarea");
      if (firstInput) firstInput.focus();
    }
  };

  GuaranteeBeneficialOwnersManager.prototype.removeOwner = function removeOwner(index) {
    if (this.ownerCount <= MIN_OWNERS || index <= 0) return;
    const remaining = [];
    for (let oldIndex = 1; oldIndex <= this.ownerCount; oldIndex += 1) {
      if (oldIndex !== index) {
        remaining.push(readOwnerValues(this.root, oldIndex, {}));
      }
    }
    this.ownerCount = Math.max(remaining.length, MIN_OWNERS);
    this.listEl.innerHTML = "";
    for (let i = 0; i < this.ownerCount; i += 1) {
      this.listEl.insertAdjacentHTML(
        "beforeend",
        buildOwnerBlock(i + 1, remaining[i] || {}, { canRemove: i + 1 > MIN_OWNERS })
      );
      this.setBlockRequired(i + 1, true);
    }
    if (this.countInput) {
      this.countInput.value = String(this.ownerCount);
    }
  };

  GuaranteeBeneficialOwnersManager.prototype.validate = function validate() {
    for (let index = 1; index <= this.ownerCount; index += 1) {
      const first = this.root.querySelector(`[name="${ownerFieldName(index, "first_name")}"]`);
      const last = this.root.querySelector(`[name="${ownerFieldName(index, "last_name")}"]`);
      const ghanaCard = this.root.querySelector(`[name="${ownerFieldName(index, "ghana_card")}"]`);
      const ownershipPercentage = this.root.querySelector(`[name="${ownerFieldName(index, "ownership_percentage")}"]`);
      const natureOfControl = this.root.querySelector(`[name="${ownerFieldName(index, "nature_of_control")}"]`);
      const email = this.root.querySelector(`[name="${ownerFieldName(index, "email")}"]`);
      const phone = this.root.querySelector(`[name="${ownerFieldName(index, "phone")}"]`);
      const address = this.root.querySelector(`[name="${ownerFieldName(index, "address")}"]`);

      if (!first || !first.value.trim() || !last || !last.value.trim()) {
        window.form3Alert(`Beneficial Owner ${index}: first name and last name are required.`);
        if (first && !first.value.trim()) first.focus();
        else if (last) last.focus();
        return false;
      }
      if (!ghanaCard || !ghanaCard.value.trim()) {
        window.form3Alert(`Beneficial Owner ${index}: Ghana Card number is required.`);
        if (ghanaCard) ghanaCard.focus();
        return false;
      }
      const percentValue = ownershipPercentage ? parsePercentValue(ownershipPercentage.value) : null;
      if (percentValue === null || percentValue <= 0) {
        window.form3Alert(`Beneficial Owner ${index}: enter a valid ownership/voting interest percentage (up to 100).`);
        if (ownershipPercentage) ownershipPercentage.focus();
        return false;
      }
      if (!natureOfControl || !natureOfControl.value.trim()) {
        window.form3Alert(`Beneficial Owner ${index}: select the nature of control.`);
        if (natureOfControl) natureOfControl.focus();
        return false;
      }
      if (!email || !email.value.trim()) {
        window.form3Alert(`Beneficial Owner ${index}: email is required.`);
        if (email) email.focus();
        return false;
      }
      if (!phone || !phone.value.trim()) {
        window.form3Alert(`Beneficial Owner ${index}: phone number is required.`);
        if (phone) phone.focus();
        return false;
      }
      if (!address || !address.value.trim()) {
        window.form3Alert(`Beneficial Owner ${index}: address is required.`);
        if (address) address.focus();
        return false;
      }
    }
    return true;
  };

  GuaranteeBeneficialOwnersManager.prototype.bindEvents = function bindEvents() {
    if (this.addBtn) {
      this.addBtn.addEventListener("click", () => this.addOwner());
    }
    if (this.listEl) {
      this.listEl.addEventListener("click", (event) => {
        const button = event.target.closest("[data-remove-beneficial-owner]");
        if (!button) return;
        const index = Number(button.getAttribute("data-remove-beneficial-owner"));
        if (index) this.removeOwner(index);
      });
    }
  };

  GuaranteeBeneficialOwnersManager.prototype.init = function init() {
    if (!this.listEl) return;
    this.renderOwners();
    this.bindEvents();
  };

  let managerInstance = null;

  window.initGuaranteeBeneficialOwnersForm = function initGuaranteeBeneficialOwnersForm(draftData) {
    const section = document.getElementById("guaranteeBeneficialOwnersSection");
    if (!section) return null;
    managerInstance = new GuaranteeBeneficialOwnersManager(section, draftData);
    managerInstance.init();
    return managerInstance;
  };

  window.validateGuaranteeBeneficialOwners = function validateGuaranteeBeneficialOwners() {
    if (!managerInstance) return true;
    return managerInstance.validate();
  };
})();
