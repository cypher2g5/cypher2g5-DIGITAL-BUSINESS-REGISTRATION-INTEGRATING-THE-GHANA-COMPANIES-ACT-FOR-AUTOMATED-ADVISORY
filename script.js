const businessForm = document.getElementById("businessForm");
if (businessForm) {
  businessForm.addEventListener("submit", (event) => {
    event.preventDefault();
    window.location.href = "ownership-info.html";
  });
}

const ownershipForm = document.getElementById("ownershipForm");
if (ownershipForm) {
  ownershipForm.addEventListener("submit", (event) => {
    event.preventDefault();
    window.location.href = "upload-documents.html";
  });
}

const submitBtn = document.getElementById("submitBtn");
if (submitBtn) {
  submitBtn.addEventListener("click", () => {
    const requiredUploads = [
      document.getElementById("idProofInput"),
      document.getElementById("businessFormInput"),
      document.getElementById("addressProofInput")
    ];
    const allUploaded = requiredUploads.every((input) => input && input.files && input.files.length > 0);
    if (!allUploaded) {
      alert("Please upload all required documents before submitting.");
      return;
    }

    alert("Application submitted successfully.");
    window.location.href = "smart-assist.html";
  });
}

const chatForm = document.getElementById("chatForm");
const chatInput = document.getElementById("chatInput");
if (chatForm && chatInput) {
  chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = chatInput.value.trim();
    if (!value) {
      alert("Please enter a message.");
      return;
    }
    alert("Smart Assist received: " + value);
    chatInput.value = "";
  });
}

const qaItems = document.querySelectorAll(".qa-item");
if (qaItems.length > 0 && chatInput) {
  qaItems.forEach((item) => {
    item.addEventListener("click", () => {
      const text = item.textContent.trim();
      chatInput.value = text;
      chatInput.focus();
    });
  });
}

const navToggles = document.querySelectorAll(".nav-toggle");
if (navToggles.length > 0) {
  navToggles.forEach((toggle) => {
    const nav = toggle.nextElementSibling;
    if (!nav || !nav.classList.contains("top-nav")) {
      return;
    }

    toggle.addEventListener("click", () => {
      const shouldOpen = !nav.classList.contains("open");
      nav.classList.toggle("open", shouldOpen);
      toggle.classList.toggle("open", shouldOpen);
      toggle.setAttribute("aria-expanded", shouldOpen ? "true" : "false");
    });
  });

  document.addEventListener("click", (event) => {
    navToggles.forEach((toggle) => {
      const nav = toggle.nextElementSibling;
      if (!nav || !nav.classList.contains("top-nav")) {
        return;
      }

      const clickedInsideHeader = toggle.parentElement && toggle.parentElement.contains(event.target);
      if (!clickedInsideHeader) {
        nav.classList.remove("open");
        toggle.classList.remove("open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  });
}

const uploadButtons = document.querySelectorAll(".upload-btn[data-target-input]");
if (uploadButtons.length > 0) {
  const uploadFields = [
    { inputId: "idProofInput", nameId: "idProofName", previewId: "idProofPreview" },
    { inputId: "businessFormInput", nameId: "businessFormName", previewId: "businessFormPreview" },
    { inputId: "addressProofInput", nameId: "addressProofName", previewId: "addressProofPreview" }
  ];

  uploadButtons.forEach((button) => {
    const targetInputId = button.getAttribute("data-target-input");
    const targetInput = targetInputId ? document.getElementById(targetInputId) : null;
    if (!targetInput) {
      return;
    }
    button.addEventListener("click", () => {
      targetInput.click();
    });
  });

  uploadFields.forEach((field) => {
    const input = document.getElementById(field.inputId);
    const fileNameEl = document.getElementById(field.nameId);
    const previewEl = document.getElementById(field.previewId);
    if (!input || !fileNameEl || !previewEl) {
      return;
    }

    input.addEventListener("change", () => {
      const file = input.files && input.files[0];
      previewEl.innerHTML = "";
      if (!file) {
        fileNameEl.textContent = "No file selected";
        return;
      }

      fileNameEl.textContent = "Selected: " + file.name;
      if (file.type.startsWith("image/")) {
        const image = document.createElement("img");
        image.src = URL.createObjectURL(file);
        image.alt = file.name;
        previewEl.appendChild(image);
        return;
      }

      if (file.type === "application/pdf") {
        previewEl.textContent = "Preview ready: PDF file selected.";
        return;
      }

      previewEl.textContent = "Preview not available for this file type.";
    });
  });
}
