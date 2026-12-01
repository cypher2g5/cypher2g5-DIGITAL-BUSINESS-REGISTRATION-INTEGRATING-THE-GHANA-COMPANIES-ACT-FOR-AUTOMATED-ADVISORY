const businessForm = document.getElementById("businessForm");

function dismissFlashMessage(message) {
  if (!message || message.classList.contains("hide")) return;
  message.classList.add("hide");
  message.classList.remove("show");
  setTimeout(() => {
    message.remove();
  }, 350);
}

function initFlashMessages() {
  const flashMessages = document.querySelectorAll(".flash-message");
  flashMessages.forEach((message) => {
    requestAnimationFrame(() => {
      message.classList.add("show");
    });

    const closeBtn = message.querySelector(".flash-close");
    if (closeBtn) {
      closeBtn.addEventListener("click", () => dismissFlashMessage(message));
    }

    setTimeout(() => dismissFlashMessage(message), 8000);
  });
}

function initDismissibleAlerts() {
  document.querySelectorAll(".alert").forEach((alert) => {
    if (alert.querySelector(".alert-dismiss-btn, .flash-close, .btn-close")) {
      return;
    }
    alert.classList.add("alert-dismissible");
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "alert-dismiss-btn";
    btn.setAttribute("aria-label", "Dismiss alert");
    btn.innerHTML = "&times;";
    btn.addEventListener("click", () => {
      alert.style.transition = "opacity 0.2s ease";
      alert.style.opacity = "0";
      setTimeout(() => alert.remove(), 200);
    });
    alert.appendChild(btn);
  });
}

initFlashMessages();
initDismissibleAlerts();

// Business name fields: must start with a letter, then letters/numbers/spaces
// only, everywhere the `data-alpha-only` marker is present. Blocks special
// characters (and a leading digit/space) as the user types instead of only
// rejecting on submit.
function initAlphaOnlyFields() {
  const DISALLOWED_CHAR_PATTERN = /[^A-Za-z0-9 ]/g;
  const LEADING_NON_LETTER_PATTERN = /^[^A-Za-z]+/;
  const WARNING_MESSAGE = "Not allowed: business name must start with a letter, and can only contain letters, numbers and spaces.";
  const WARNING_HIDE_MS = 3000;

  function getFeedback(input) {
    if (input._alphaFeedbackEl) return input._alphaFeedbackEl;
    var feedback = document.createElement("div");
    feedback.className = "alpha-only-feedback";
    feedback.setAttribute("aria-live", "polite");
    input.insertAdjacentElement("afterend", feedback);
    input._alphaFeedbackEl = feedback;
    return feedback;
  }

  function showWarning(input) {
    var feedback = getFeedback(input);
    feedback.textContent = WARNING_MESSAGE;
    feedback.classList.add("is-visible");
    if (feedback._hideTimer) clearTimeout(feedback._hideTimer);
    feedback._hideTimer = setTimeout(function () {
      feedback.classList.remove("is-visible");
    }, WARNING_HIDE_MS);
  }

  function sanitize(input) {
    const cleaned = input.value
      .replace(DISALLOWED_CHAR_PATTERN, "")
      .replace(LEADING_NON_LETTER_PATTERN, "");
    if (cleaned !== input.value) {
      const pos = input.selectionStart ? input.selectionStart - (input.value.length - cleaned.length) : cleaned.length;
      input.value = cleaned;
      if (typeof pos === "number" && pos >= 0) {
        try { input.setSelectionRange(pos, pos); } catch (err) { /* ignore */ }
      }
      showWarning(input);
    }
  }

  function bind(input) {
    if (input.getAttribute("data-alpha-only-bound") === "true") return;
    input.setAttribute("data-alpha-only-bound", "true");
    input.addEventListener("input", () => sanitize(input));
    input.addEventListener("paste", () => setTimeout(() => sanitize(input), 0));
  }

  document.querySelectorAll("input[data-alpha-only]").forEach(bind);

  const observer = new MutationObserver(() => {
    document.querySelectorAll("input[data-alpha-only]").forEach(bind);
  });
  observer.observe(document.body, { childList: true, subtree: true });
}

initAlphaOnlyFields();

const phoneInputSelectors = [
  "#contactNumber",
  "input[name='cls_mobile1']",
  "input[name='cls_mobile2']",
  "input[name='cls_phone1']",
  "input[name='cls_phone2']"
];

const phoneInputs = document.querySelectorAll(phoneInputSelectors.join(","));
if (phoneInputs.length > 0) {
  phoneInputs.forEach((input) => {
    input.setAttribute("inputmode", "numeric");
    input.setAttribute("maxlength", "10");
    input.addEventListener("input", () => {
      input.value = input.value.replace(/\D/g, "").slice(0, 10);
    });
  });
}

if (businessForm) {
  const contactNumberInput = document.getElementById("contactNumber");
  if (contactNumberInput) {
    contactNumberInput.addEventListener("input", () => {
      contactNumberInput.value = contactNumberInput.value.replace(/\D/g, "");
    });
  }

  businessForm.addEventListener("submit", (event) => {
    const passwordInput = document.getElementById("accountPassword");
    const confirmPasswordInput = document.getElementById("confirmAccountPassword");
    const contactNumber = document.getElementById("contactNumber");

    if (contactNumber && !/^\d+$/.test(contactNumber.value)) {
      event.preventDefault();
      alert("Contact number must contain numbers only.");
      contactNumber.focus();
      return;
    }

    if (passwordInput && confirmPasswordInput && passwordInput.value !== confirmPasswordInput.value) {
      event.preventDefault();
      alert("Password and confirm password must match.");
      confirmPasswordInput.focus();
      return;
    }
  });
}

const ownershipForm = document.getElementById("ownershipForm");
if (ownershipForm) {
  ownershipForm.addEventListener("submit", (event) => {
    const ownershipShareInput = document.getElementById("ownershipShare");
    if (ownershipShareInput && ownershipShareInput.value.trim() === "") {
      event.preventDefault();
      alert("Ownership share is required.");
      ownershipShareInput.focus();
    }
  });
}

const uploadForm = document.getElementById("uploadForm");
if (uploadForm) {
  uploadForm.addEventListener("submit", (event) => {
    const requiredUploads = [
      document.getElementById("idProofInput"),
      document.getElementById("businessFormInput"),
      document.getElementById("addressProofInput")
    ];
    const allUploaded = requiredUploads.every((input) => input && input.files && input.files.length > 0);
    if (!allUploaded) {
      event.preventDefault();
      alert("Please upload all required documents before submitting.");
    }
  });
}

const renderBotText = (text) => {
  let s = String(text || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
  // Markdown external links [label](https://…) — new tab
  s = s.replace(
    /\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g,
    '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>'
  );
  // Markdown internal portal links [label](/path/) — same tab
  s = s.replace(
    /\[([^\]]+)\]\((\/[^)]*)\)/g,
    '<a href="$2">$1</a>'
  );
  // Bare external URLs
  s = s.replace(
    /(?<![="'])(https?:\/\/[^\s<>"'&]+)/g,
    '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>'
  );
  // Portal keyword auto-linking. Alternation (<a>…</a>)|(phrase) ensures
  // text already inside a link tag is never re-wrapped.
  const _pl = (pattern, url, label) => {
    s = s.replace(
      new RegExp("(<a[^>]*>[\\s\\S]*?<\\/a>)|(?:" + pattern + ")", "gi"),
      (match, already) => already !== undefined ? already : '<a href="' + url + '">' + label + '</a>'
    );
  };
  _pl("\\bsign[\\s\\-]?up\\b(?!\\s+for\\b)",              "/signup/",                   "Sign Up");
  _pl("\\bcreate(?:\\s+an?)?\\s+account\\b",               "/signup/",                   "Create Account");
  _pl("\\bsign[\\s\\-]?in\\b",                             "/account/",                  "Sign In");
  _pl("\\blog[\\s\\-]?in\\b",                              "/account/",                  "Log In");
  _pl("\\byour\\s+dashboard\\b",                           "/dashboard/",                "your Dashboard");
  _pl("\\bthe\\s+dashboard\\b",                            "/dashboard/",                "the Dashboard");
  _pl("\\bmy\\s+applications?\\b",                         "/user-applications/",         "My Applications");
  _pl("\\btrack(?:\\s+(?:your?|my))?\\s+application\\b",   "/user-applications/",         "Track Application");
  _pl("\\bapplication\\s+status\\b",                       "/user-applications/",         "Application Status");
  _pl("\\bupload(?:\\s+your?)?\\s+documents?\\b",          "/upload-documents/",          "Upload Documents");
  _pl("\\bforgot(?:\\s+your?)?\\s+password\\b",            "/account/forgot-password/",  "Forgot Password");
  _pl("\\breset(?:\\s+your?)?\\s+password\\b",             "/account/forgot-password/",  "Reset Password");
  _pl("\\bcontact\\s+us\\b",                               "/contact/",                   "Contact Us");
  return s.replace(/\n/g, "<br>");
};

// Tracks the running conversation for one chat widget so follow-up questions
// ("what about a company?", "how much does that cost?") can be resolved
// server-side. Only the last few turns are kept and each is truncated — the
// backend bounds this again, this just avoids posting a huge payload.
const createConversation = (maxTurns = 6, maxChars = 1000) => {
  const turns = [];
  return {
    add(role, content) {
      const text = String(content || "").trim();
      if (!text) return;
      turns.push({ role, content: text.slice(0, maxChars) });
      while (turns.length > maxTurns) turns.shift();
    },
    // History to send with the *next* question, excluding that question itself.
    serialize() {
      return turns.length ? JSON.stringify(turns) : "";
    },
  };
};

const chatForm = document.getElementById("chatForm");
const chatInput = document.getElementById("chatInput");
const chatMessages = document.getElementById("chatMessages");
if (chatForm && chatInput) {
  const smartConversation = createConversation();
  const smartGetCsrf = () => {
    const fromForm = document.querySelector("input[name='csrfmiddlewaretoken']");
    if (fromForm && fromForm.value) return fromForm.value;
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  };

  const smartAppend = (text, role) => {
    if (!chatMessages) {
      alert(text);
      return null;
    }
    const bubble = document.createElement("div");
    bubble.className = `chat-bubble chat-bubble-${role === "user" ? "user" : "bot"}`;
    if (role === "user") {
      bubble.textContent = text;
    } else {
      bubble.innerHTML = renderBotText(text);
    }
    chatMessages.appendChild(bubble);
    chatMessages.scrollTop = chatMessages.scrollHeight;
    return bubble;
  };

  chatForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const value = chatInput.value.trim();
    if (!value) {
      chatInput.focus();
      return;
    }
    smartAppend(value, "user");
    chatInput.value = "";
    const pending = smartAppend("Thinking...", "bot");
    try {
      const body = new URLSearchParams();
      body.set("question", value);
      // Serialize before recording this turn, so history is prior context only.
      const priorHistory = smartConversation.serialize();
      if (priorHistory) body.set("history", priorHistory);
      smartConversation.add("user", value);
      const response = await fetch("/bot-ask/", {
        method: "POST",
        headers: {
          "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
          "X-CSRFToken": smartGetCsrf(),
          "X-Requested-With": "XMLHttpRequest",
        },
        body: body.toString(),
      });
      const payload = await response.json().catch(() => ({}));
      const text = payload && payload.ok && payload.answer
        ? payload.answer
        : (payload && payload.answer) || "Sorry, I couldn't answer that. Please try again.";
      smartConversation.add("bot", text);
      if (pending) {
        pending.innerHTML = renderBotText(text);
      } else {
        smartAppend(text, "bot");
      }
    } catch (err) {
      if (pending) pending.innerHTML = renderBotText("Network issue. Please try again.");
    }
  });
}

const botFab = document.getElementById("botFab");
const botPanel = document.getElementById("botPanel");
const botClose = document.getElementById("botClose");
const botForm = document.getElementById("botForm");
const botInput = document.getElementById("botInput");
const botMessages = document.getElementById("botMessages");
const botQuickButtons = document.querySelectorAll(".bot-quick-btn");

if (botFab && botPanel && botForm && botInput && botMessages) {
  const botConversation = createConversation();
  const addBotMessage = (text, type) => {
    const item = document.createElement("p");
    item.className = `bot-message ${type === "user" ? "bot-message-user" : "bot-message-assistant"}`;
    if (type === "user") {
      item.textContent = text;
    } else {
      item.innerHTML = renderBotText(text);
    }
    botMessages.appendChild(item);
    botMessages.scrollTop = botMessages.scrollHeight;
    return item;
  };

  const getCsrfToken = () => {
    const fromForm = document.querySelector("input[name='csrfmiddlewaretoken']");
    if (fromForm && fromForm.value) return fromForm.value;
    const match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  };

  const askAssistant = async (text) => {
    const pending = addBotMessage("Thinking...", "assistant");
    try {
      const body = new URLSearchParams();
      body.set("question", text);
      // Serialize before recording this turn, so history is prior context only.
      const priorHistory = botConversation.serialize();
      if (priorHistory) body.set("history", priorHistory);
      botConversation.add("user", text);
      const response = await fetch("/bot-ask/", {
        method: "POST",
        headers: {
          "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
          "X-CSRFToken": getCsrfToken(),
          "X-Requested-With": "XMLHttpRequest",
        },
        body: body.toString(),
      });
      const payload = await response.json().catch(() => ({}));
      // Prefer any answer the server sent, even on a fallback — those carry
      // useful guidance ("I can help with…") that the generic notice loses.
      const answer = (payload && payload.answer)
        || "I'm having trouble answering right now. Please try again shortly.";
      botConversation.add("bot", answer);
      pending.innerHTML = renderBotText(answer);
    } catch (err) {
      pending.innerHTML = renderBotText("Network issue. Please try again in a moment.");
    }
    botMessages.scrollTop = botMessages.scrollHeight;
  };

  const openBot = () => {
    botPanel.classList.add("open");
    botPanel.setAttribute("aria-hidden", "false");
    botInput.focus();
  };

  const closeBotPanel = () => {
    botPanel.classList.remove("open");
    botPanel.setAttribute("aria-hidden", "true");
  };

  botFab.addEventListener("click", openBot);
  botClose.addEventListener("click", closeBotPanel);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && botPanel.classList.contains("open")) {
      closeBotPanel();
    }
  });
  document.addEventListener("click", (event) => {
    const clickedInsidePanel = botPanel.contains(event.target);
    const clickedFab = botFab.contains(event.target);
    if (!clickedInsidePanel && !clickedFab && botPanel.classList.contains("open")) {
      closeBotPanel();
    }
  });

  botQuickButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const text = button.textContent.trim();
      botInput.value = text;
      botInput.focus();
    });
  });

  botForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = botInput.value.trim();
    if (!text) {
      return;
    }
    addBotMessage(text, "user");
    botInput.value = "";
    askAssistant(text);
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
  window.__primaryNavToggleBound = true;
  navToggles.forEach((toggle) => {
    const header = toggle.closest(".top-bar");
    const nav = header ? header.querySelector(".top-nav") : null;
    if (!header || !nav) {
      return;
    }

    toggle.addEventListener("click", (event) => {
      event.stopPropagation();
      const shouldOpen = !header.classList.contains("nav-open");
      header.classList.toggle("nav-open", shouldOpen);
      nav.classList.toggle("open", shouldOpen);
      toggle.classList.toggle("open", shouldOpen);
      toggle.setAttribute("aria-expanded", shouldOpen ? "true" : "false");
    });
  });

  document.addEventListener("click", (event) => {
    navToggles.forEach((toggle) => {
      const header = toggle.closest(".top-bar");
      if (!header) {
        return;
      }

      const clickedInsideHeader = header.contains(event.target);
      if (!clickedInsideHeader) {
        header.classList.remove("nav-open");
        const nav = header.querySelector(".top-nav");
        if (nav) {
          nav.classList.remove("open");
        }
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

const passwordToggles = document.querySelectorAll(".password-toggle[data-target]");
if (passwordToggles.length > 0) {
  passwordToggles.forEach((toggle) => {
    const inputId = toggle.getAttribute("data-target");
    const input = inputId ? document.getElementById(inputId) : null;
    const icon = toggle.querySelector("i");
    if (!input) {
      return;
    }

    toggle.addEventListener("click", () => {
      const showText = input.type === "password";
      input.type = showText ? "text" : "password";
      if (icon) {
        icon.classList.toggle("fa-eye", !showText);
        icon.classList.toggle("fa-eye-slash", showText);
      }
      toggle.setAttribute("aria-label", showText ? "Hide password" : "Show password");
    });
  });
}

const accountModal = document.getElementById("accountModal");
const accountModalBody = document.getElementById("accountModalBody");
const closeAccountModal = document.getElementById("closeAccountModal");
const detailButtons = document.querySelectorAll(".view-detail-btn");

if (accountModal && accountModalBody && detailButtons.length > 0) {
  const closeModal = () => {
    accountModal.classList.remove("open");
    document.body.style.overflow = "";
  };

  detailButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const name = button.getAttribute("data-account-name") || "-";
      const email = button.getAttribute("data-account-email") || "-";
      const role = button.getAttribute("data-account-role") || "-";
      const created = button.getAttribute("data-account-created") || "-";
      const businessRaw = button.getAttribute("data-account-business") || "{}";
      const ownershipRaw = button.getAttribute("data-account-ownership") || "{}";
      let business = {};
      let ownership = {};
      try {
        business = JSON.parse(businessRaw);
      } catch (error) {
        business = {};
      }
      try {
        ownership = JSON.parse(ownershipRaw);
      } catch (error) {
        ownership = {};
      }

      accountModalBody.innerHTML = `
        <div class="modal-section">
          <h4>Account</h4>
          <p><strong>Full Name:</strong> ${name}</p>
          <p><strong>Email:</strong> ${email}</p>
          <p><strong>Role:</strong> ${role}</p>
          <p><strong>Created At:</strong> ${created}</p>
        </div>
        <div class="modal-section">
          <h4>Business Details</h4>
          <p><strong>Business Name:</strong> ${business.business_name || "-"}</p>
          <p><strong>Business Type:</strong> ${business.business_type || "-"}</p>
          <p><strong>Owner Name:</strong> ${business.owner_name || "-"}</p>
          <p><strong>Contact Number:</strong> ${business.contact_number || "-"}</p>
        </div>
        <div class="modal-section">
          <h4>Ownership Details</h4>
          <p><strong>Owner Full Name:</strong> ${ownership.owner_full_name || "-"}</p>
          <p><strong>ID/Passport:</strong> ${ownership.owner_id_number || "-"}</p>
          <p><strong>Nationality:</strong> ${ownership.owner_nationality || "-"}</p>
          <p><strong>Ownership Share:</strong> ${ownership.ownership_share || "-"}</p>
          <p><strong>Address:</strong> ${ownership.owner_address || "-"}</p>
        </div>
        <div style="margin-top:18px;text-align:right;">
          <button type="button" id="accountModalCloseFooter" style="display:inline-flex;align-items:center;gap:6px;padding:8px 18px;font-size:13px;font-weight:700;border-radius:8px;border:1px solid #d6e0ee;background:#f8fbff;color:#1e4b85;cursor:pointer;transition:background .17s ease,box-shadow .17s ease,transform .14s ease;">
            <i class="bx bx-x"></i> Close
          </button>
        </div>
      `;
      accountModal.classList.add("open");
      document.body.style.overflow = "hidden";
      const footerClose = document.getElementById("accountModalCloseFooter");
      if (footerClose) footerClose.addEventListener("click", closeModal);
    });
  });

  if (closeAccountModal) {
    closeAccountModal.addEventListener("click", closeModal);
  }

  accountModal.addEventListener("click", (event) => {
    if (event.target === accountModal) {
      closeModal();
    }
  });
}

const form3NotesModal = document.getElementById("form3NotesModal");
const form3NotesClose = document.getElementById("form3NotesClose");
const form3NotesContinue = document.getElementById("form3NotesContinue");

if (form3NotesModal) {
  const closeForm3Notes = () => {
    form3NotesModal.classList.remove("open");
    document.body.style.overflow = "";
  };

  form3NotesModal.classList.add("open");
  document.body.style.overflow = "hidden";

  if (form3NotesClose) {
    form3NotesClose.addEventListener("click", closeForm3Notes);
  }
  if (form3NotesContinue) {
    form3NotesContinue.addEventListener("click", closeForm3Notes);
  }
  form3NotesModal.addEventListener("click", (event) => {
    if (event.target === form3NotesModal) {
      closeForm3Notes();
    }
  });
}

const ghanaRegionDistricts = {
  "Greater Accra Region": [
    "Accra Metropolitan",
    "Tema Metropolitan",
    "Ga East Municipal",
    "Ga West Municipal",
    "Ga South Municipal",
    "Ga Central Municipal",
    "Adenta Municipal",
    "Ledzokuku Municipal",
    "Krowor Municipal",
    "La Dade Kotopon Municipal",
    "La Nkwantanang Madina Municipal",
    "Ashaiman Municipal",
    "Tema West Municipal",
    "Ayawaso Central Municipal",
    "Ayawaso East Municipal",
    "Ayawaso North Municipal",
    "Ayawaso West Municipal",
    "Okaikwei North Municipal",
    "Ablekuma North Municipal",
    "Ablekuma Central Municipal",
    "Ablekuma West Municipal",
    "Ablekuma South Municipal",
    "Weija Gbawe Municipal",
    "Shai Osudoku District",
    "Ningo Prampram District",
    "Ada East District",
    "Ada West District",
    "Ga North Municipal",
    "Korle Klottey Municipal"
  ],
  "Ashanti Region": [
    "Kumasi Metropolitan",
    "Asokore Mampong Municipal",
    "Obuasi Municipal",
    "Obuasi East District",
    "Ejisu Municipal",
    "Juaben Municipal",
    "Bosomtwe District",
    "Atwima Kwanwoma District",
    "Atwima Nwabiagya Municipal",
    "Atwima Nwabiagya North District",
    "Atwima Mponua District",
    "Kwabre East Municipal",
    "Afigya Kwabre North District",
    "Afigya Kwabre South District",
    "Sekyere South District",
    "Sekyere Central District",
    "Sekyere East District",
    "Sekyere Kumawu District",
    "Asante Akim Central Municipal",
    "Asante Akim North District",
    "Asante Akim South Municipal",
    "Amansie West District",
    "Amansie Central District",
    "Amansie South District",
    "Adansi North District",
    "Adansi South District",
    "Ahafo Ano North Municipal",
    "Ahafo Ano South West District",
    "Ahafo Ano South East District",
    "Offinso Municipal",
    "Offinso North District",
    "Mampong Municipal",
    "Ejura Sekyedumase Municipal",
    "Bosome Freho District",
    "Kwadaso Municipal",
    "Suame Municipal",
    "Old Tafo Municipal",
    "Oforikrom Municipal",
    "Asokwa Municipal",
    "Sekyere Afram Plains District"
  ],
  "Western Region": [
    "Sekondi Takoradi Metropolitan",
    "Effia Kwesimintsim Municipal",
    "Shama District",
    "Ahanta West Municipal",
    "Nzema East Municipal",
    "Ellembelle District",
    "Jomoro Municipal",
    "Tarkwa Nsuaem Municipal",
    "Prestea Huni Valley Municipal",
    "Wassa East District",
    "Mpohor District",
    "Wassa Amenfi East Municipal",
    "Wassa Amenfi Central District",
    "Wassa Amenfi West Municipal"
  ],
  "Western North Region": [
    "Sefwi Wiawso Municipal",
    "Bibiani Anhwiaso Bekwai Municipal",
    "Aowin Municipal",
    "Suaman District",
    "Bodi District",
    "Juaboso District",
    "Bia West District",
    "Bia East District",
    "Akontombra District"
  ],
  "Central Region": [
    "Cape Coast Metropolitan",
    "Komenda Edina Eguafo Abirem Municipal",
    "Abura Asebu Kwamankese District",
    "Mfantsiman Municipal",
    "Ekumfi District",
    "Gomoa East District",
    "Gomoa West District",
    "Gomoa Central District",
    "Awutu Senya East Municipal",
    "Awutu Senya West District",
    "Effutu Municipal",
    "Agona East District",
    "Agona West Municipal",
    "Asikuma Odoben Brakwa District",
    "Ajumako Enyan Essiam District",
    "Assin North District",
    "Assin South District",
    "Assin Central Municipal",
    "Twifo Atti Morkwa District",
    "Twifo Hemang Lower Denkyira District",
    "Upper Denkyira East Municipal",
    "Upper Denkyira West District"
  ],
  "Eastern Region": [
    "New Juaben South Municipal",
    "New Juaben North Municipal",
    "Yilo Krobo Municipal",
    "Lower Manya Krobo Municipal",
    "Upper Manya Krobo District",
    "Akuapem North Municipal",
    "Akuapem South District",
    "Okere District",
    "Akwapim South Municipal",
    "Nsawam Adoagyiri Municipal",
    "Suhum Municipal",
    "Ayensuano District",
    "Fanteakwa North District",
    "Fanteakwa South District",
    "Abuakwa North Municipal",
    "Abuakwa South Municipal",
    "Akyemansa District",
    "Kwaebibirem Municipal",
    "Denkyembour District",
    "Birim Central Municipal",
    "Birim North District",
    "Birim South District",
    "Atiwa East District",
    "Atiwa West District",
    "Kwahu West Municipal",
    "Kwahu South District",
    "Kwahu East District",
    "Kwahu Afram Plains North District",
    "Kwahu Afram Plains South District",
    "Asuogyaman District",
    "Upper West Akim District",
    "West Akim Municipal",
    "Achiase District"
  ],
  "Volta Region": [
    "Ho Municipal",
    "Ho West District",
    "Adaklu District",
    "Agotime Ziope District",
    "South Dayi District",
    "North Dayi District",
    "Kpando Municipal",
    "Biakoye District",
    "Jasikan District",
    "Kadjebi District",
    "Hohoe Municipal",
    "Afadzato South District",
    "Keta Municipal",
    "Ketu North Municipal",
    "Ketu South Municipal",
    "Anloga District",
    "Akatsi North District",
    "Akatsi South District"
  ],
  "Oti Region": [
    "Dambai Municipal",
    "Krachi East Municipal",
    "Krachi Nchumuru District",
    "Krachi West District",
    "Nkwanta South Municipal",
    "Nkwanta North District",
    "Biakoye District",
    "Jasikan District",
    "Kadjebi District"
  ],
  "Northern Region": [
    "Tamale Metropolitan",
    "Sagnarigu Municipal",
    "Kumbungu District",
    "Savelugu Municipal",
    "Nanton District",
    "Tolon District",
    "Zabzugu District",
    "Tatale Sanguli District",
    "Yendi Municipal",
    "Mion District",
    "Gushegu Municipal",
    "Karaga District",
    "Saboba District",
    "Chereponi District",
    "Nanumba North Municipal",
    "Nanumba South District"
  ],
  "North East Region": [
    "Nalerigu Gambaga Municipal",
    "West Mamprusi Municipal",
    "East Mamprusi Municipal",
    "Mamprugu Moagduri District",
    "Bunkpurugu Nakpanduri District",
    "Yunyoo Nasuan District"
  ],
  "Savannah Region": [
    "Damongo Municipal",
    "Bole District",
    "Sawla Tuna Kalba District",
    "West Gonja Municipal",
    "North Gonja District",
    "Central Gonja District",
    "East Gonja Municipal"
  ],
  "Upper East Region": [
    "Bolgatanga Municipal",
    "Bolgatanga East District",
    "Talensi District",
    "Nabdam District",
    "Bongo District",
    "Kassena Nankana Municipal",
    "Kassena Nankana West District",
    "Builsa North Municipal",
    "Builsa South District",
    "Pusiga District",
    "Tempane District",
    "Binduri District",
    "Garu District",
    "Zebilla District",
    "Bawku West District"
  ],
  "Upper West Region": [
    "Wa Municipal",
    "Wa East District",
    "Wa West District",
    "Nadowli Kaleo District",
    "Daffiama Bussie Issa District",
    "Lawra Municipal",
    "Nandom Municipal",
    "Jirapa Municipal",
    "Lambussie Karni District",
    "Sissala East Municipal",
    "Sissala West District"
  ],
  "Bono Region": [
    "Sunyani Municipal",
    "Sunyani West District",
    "Dormaa Central Municipal",
    "Dormaa East District",
    "Dormaa West District",
    "Berekum Municipal",
    "Berekum West District",
    "Jaman North District",
    "Jaman South Municipal",
    "Tain District",
    "Wenchi Municipal",
    "Banda District"
  ],
  "Bono East Region": [
    "Techiman Municipal",
    "Techiman North District",
    "Kintampo North Municipal",
    "Kintampo South District",
    "Nkoranza North District",
    "Nkoranza South Municipal",
    "Atebubu Amantin Municipal",
    "Sene East District",
    "Sene West District",
    "Pru East District",
    "Pru West District"
  ],
  "Ahafo Region": [
    "Goaso Municipal",
    "Asunafo North Municipal",
    "Asunafo South District",
    "Tano North Municipal",
    "Tano South Municipal",
    "Asutifi North District",
    "Asutifi South District"
  ]
};

const regionSelects = document.querySelectorAll("select[data-district-target]");
if (regionSelects.length > 0) {
  const regionNames = Object.keys(ghanaRegionDistricts);

  const fillSelect = (selectEl, options, placeholder) => {
    const selectedValue = selectEl.value;
    selectEl.innerHTML = "";
    const placeholderOption = document.createElement("option");
    placeholderOption.value = "";
    placeholderOption.textContent = placeholder;
    selectEl.appendChild(placeholderOption);

    options.forEach((value) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = value;
      selectEl.appendChild(option);
    });

    if (selectedValue && options.includes(selectedValue)) {
      selectEl.value = selectedValue;
    }
  };

  regionSelects.forEach((regionSelect) => {
    const districtSelectId = regionSelect.getAttribute("data-district-target");
    const districtSelect = districtSelectId ? document.getElementById(districtSelectId) : null;
    if (!districtSelect) {
      return;
    }

    fillSelect(regionSelect, regionNames, "Select region");
    fillSelect(districtSelect, [], "Select district");

    const syncDistrictOptions = () => {
      const selectedRegion = regionSelect.value;
      const districts = ghanaRegionDistricts[selectedRegion] || [];
      fillSelect(districtSelect, districts, "Select district");
      districtSelect.disabled = !selectedRegion;
    };

    regionSelect.addEventListener("change", syncDistrictOptions);
    syncDistrictOptions();
  });
}

const natureOthersCheckbox = document.getElementById("nature_others");
const natureOthersWrap = document.getElementById("natureOthersWrap");
const natureOthersInput = document.getElementById("nature_others_specify");

if (natureOthersCheckbox && natureOthersWrap && natureOthersInput) {
  const syncNatureOthers = () => {
    const show = natureOthersCheckbox.checked;
    natureOthersWrap.hidden = !show;
    natureOthersWrap.setAttribute("aria-hidden", show ? "false" : "true");
    natureOthersCheckbox.setAttribute("aria-expanded", show ? "true" : "false");
    natureOthersInput.required = show;
    natureOthersInput.disabled = !show;
    if (!show) {
      natureOthersInput.value = "";
    }
  };

  natureOthersCheckbox.addEventListener("change", syncNatureOthers);
  syncNatureOthers();
}

const form3FileInputs = document.querySelectorAll(".form3-form input[type='file'][name]");
if (form3FileInputs.length > 0) {
  const filePickers = document.querySelectorAll(".form3-doc-picker[data-target-file-input]");
  filePickers.forEach((picker) => {
    picker.addEventListener("click", () => {
      const targetId = picker.getAttribute("data-target-file-input");
      const targetInput = targetId ? document.getElementById(targetId) : null;
      if (targetInput) {
        targetInput.click();
      }
    });
  });

  form3FileInputs.forEach((input) => {
    const fileNameTarget = document.querySelector(`[data-file-name-for='${input.name}']`);
    if (!fileNameTarget) {
      return;
    }

    const syncFileName = () => {
      const file = input.files && input.files[0];
      fileNameTarget.textContent = file ? `Selected: ${file.name}` : "No file selected";
    };

    input.addEventListener("change", syncFileName);
    syncFileName();
  });
}

const registerCompanyForm = document.querySelector(".form3-form");
const registerCompanyDraftNode = document.getElementById("registerCompanyDraftData");
if (registerCompanyForm && registerCompanyDraftNode) {
  const applyDraftValues = (draftValues) => {
    const entries = Object.entries(draftValues || {});
    entries.forEach(([name, value]) => {
      const field = registerCompanyForm.querySelector(`[name='${name}']`);
      if (!field) {
        return;
      }
      if (field.type === "checkbox") {
        field.checked = value === "on" || value === "true" || value === "1" || value === true;
        return;
      }
      if (field.type !== "file") {
        field.value = value ?? "";
      }
    });

    const natureOthersCheckboxAfterDraft = document.getElementById("nature_others");
    if (natureOthersCheckboxAfterDraft) {
      natureOthersCheckboxAfterDraft.dispatchEvent(new Event("change"));
    }
    const regionDraftSelects = registerCompanyForm.querySelectorAll("select[data-district-target]");
    regionDraftSelects.forEach((selectEl) => {
      selectEl.dispatchEvent(new Event("change"));
    });
  };

  try {
    const draftValues = JSON.parse(registerCompanyDraftNode.textContent || "{}");
    applyDraftValues(draftValues);
  } catch (error) {
    // Ignore invalid payload.
  }

  const csrfInput = registerCompanyForm.querySelector("input[name='csrfmiddlewaretoken']");
  const saveDraftUrl = "/register-company/draft-autosave/";
  let draftTimer = null;
  let savingInFlight = false;

  const queueDraftSave = () => {
    if (savingInFlight) {
      return;
    }
    if (draftTimer) {
      clearTimeout(draftTimer);
    }
    draftTimer = setTimeout(async () => {
      if (!csrfInput) return;
      savingInFlight = true;
      const data = new URLSearchParams();
      const formData = new FormData(registerCompanyForm);
      formData.forEach((value, key) => {
        if (value instanceof File) {
          return;
        }
        data.append(key, String(value));
      });
      data.append("action_name", "autosave");
      try {
        await fetch(saveDraftUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
            "X-CSRFToken": csrfInput.value,
          },
          body: data.toString(),
          credentials: "same-origin",
        });
      } catch (error) {
        // Keep silent; user can still save manually.
      } finally {
        savingInFlight = false;
      }
    }, 1500);
  };

  registerCompanyForm.addEventListener("input", queueDraftSave);
  registerCompanyForm.addEventListener("change", queueDraftSave);
}

const adminAppsTable = document.getElementById("adminApplicationsTable");
const adminAppSearch = document.getElementById("adminAppSearch");
const adminAppTabLinks = document.querySelectorAll(".admin-app-tabs .tabs-nav a[data-admin-tab-status]");

if (adminAppsTable && adminAppSearch) {
  const tableBody = adminAppsTable.querySelector("tbody");
  const rows = tableBody ? Array.from(tableBody.querySelectorAll("tr[data-search]")) : [];
  const emptyRow = document.getElementById("adminAppsEmptyRow");
  let activeStatus = "all";

  const filterRows = () => {
    const searchValue = adminAppSearch.value.trim().toLowerCase();
    const statusValue = activeStatus;
    let visibleCount = 0;

    rows.forEach((row) => {
      const rowSearch = row.getAttribute("data-search") || "";
      const rowStatus = row.getAttribute("data-status") || "";
      const matchesSearch = !searchValue || rowSearch.includes(searchValue);
      const matchesStatus = statusValue === "all" || rowStatus === statusValue;
      const show = matchesSearch && matchesStatus;
      row.style.display = show ? "" : "none";
      if (show) {
        visibleCount += 1;
      }
    });

    if (emptyRow) {
      emptyRow.style.display = visibleCount === 0 ? "" : "none";
      const emptyCell = emptyRow.querySelector("td");
      if (emptyCell && visibleCount === 0) {
        emptyCell.textContent = "No applications match your search/filter.";
      }
    }
  };

  adminAppSearch.addEventListener("input", filterRows);
  const tabsStage = document.querySelector(".admin-app-tabs-stage");
  const stagePanels = tabsStage ? Array.from(tabsStage.querySelectorAll(":scope > div")) : [];
  const activateTab = (link) => {
    if (!link) return;
    const tabListItems = document.querySelectorAll(".admin-app-tabs .tabs-nav li");
    tabListItems.forEach((li) => li.classList.remove("tab-active"));
    const parentLi = link.closest("li");
    if (parentLi) parentLi.classList.add("tab-active");

    const targetSelector = link.getAttribute("href") || "";
    stagePanels.forEach((panel) => {
      panel.style.display = targetSelector && `#${panel.id}` === targetSelector ? "block" : "none";
    });
  };

  if (adminAppTabLinks.length > 0) {
    adminAppTabLinks.forEach((link) => {
      link.addEventListener("click", (event) => {
        event.preventDefault();
        const status = link.getAttribute("data-admin-tab-status") || "all";
        activeStatus = status;
        activateTab(link);
        filterRows();
      });
    });
    activateTab(adminAppTabLinks[0]);
  }
  filterRows();
}

const appReviewModal = document.getElementById("applicationReviewModal");
const appReviewBody = document.getElementById("applicationReviewBody");
const appReviewClose = document.getElementById("closeApplicationReviewModal");
const appReviewButtons = document.querySelectorAll(".admin-app-review-btn");
const modalApproveApplicationId = document.getElementById("modalApproveApplicationId");
const modalRejectApplicationId = document.getElementById("modalRejectApplicationId");
const appEmailButtons = document.querySelectorAll(".admin-app-email-btn");
const appEditButtons = document.querySelectorAll("[data-open-edit-modal]");
const appEditModal = document.getElementById("applicationEditModal");
const closeApplicationEditModal = document.getElementById("closeApplicationEditModal");
const cancelApplicationEditModal = document.getElementById("cancelApplicationEditModal");
const editApplicationId = document.getElementById("editApplicationId");
const editCompanyName = document.getElementById("editCompanyName");
const editBusinessType = document.getElementById("editBusinessType");
const editFormPayloadJson = document.getElementById("editFormPayloadJson");
const editFormPayloadFields = document.getElementById("editFormPayloadFields");
const appReturnButtons = document.querySelectorAll("[data-open-return-modal]");
const appReturnModal = document.getElementById("applicationReturnModal");
const closeApplicationReturnModal = document.getElementById("closeApplicationReturnModal");
const cancelApplicationReturnModal = document.getElementById("cancelApplicationReturnModal");
const appRejectButtons = document.querySelectorAll("[data-open-reject-modal]");
const appRejectModal = document.getElementById("applicationRejectModal");
const closeApplicationRejectModal = document.getElementById("closeApplicationRejectModal");
const cancelApplicationRejectModal = document.getElementById("cancelApplicationRejectModal");
const rejectApplicationId = document.getElementById("rejectApplicationId");
const rejectApplicantEmail = document.getElementById("rejectApplicantEmail");
const rejectCompanyName = document.getElementById("rejectCompanyName");
const rejectReviewerMessage = document.getElementById("rejectReviewerMessage");
const returnApplicationId = document.getElementById("returnApplicationId");
const returnApplicantEmail = document.getElementById("returnApplicantEmail");
const returnCompanyName = document.getElementById("returnCompanyName");
const returnReviewerMessage = document.getElementById("returnReviewerMessage");
const appEmailModal = document.getElementById("applicationEmailModal");
const closeApplicationEmailModal = document.getElementById("closeApplicationEmailModal");
const cancelApplicationEmailModal = document.getElementById("cancelApplicationEmailModal");
const appEmailTargetEmail = document.getElementById("appEmailTargetEmail");
const appEmailCompanyName = document.getElementById("appEmailCompanyName");
const appEmailDisplay = document.getElementById("appEmailDisplay");
const appCompanyDisplay = document.getElementById("appCompanyDisplay");
const appEmailSubject = document.getElementById("appEmailSubject");
const appEmailMessage = document.getElementById("appEmailMessage");

if (appReviewModal && appReviewBody && appReviewButtons.length > 0) {
  const prettifyKey = (key) => {
    const source = String(key || "")
      .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
      .replace(/[_-]+/g, " ")
      .trim();
    if (!source) return "-";
    return source.charAt(0).toUpperCase() + source.slice(1);
  };

  const formatValue = (value) => {
    if (value === null || value === undefined || value === "") return "-";
    if (typeof value === "boolean") return value ? "Yes" : "No";
    return String(value);
  };

  const renderValueRows = (label, value) => {
    const safeLabel = prettifyKey(label);
    if (Array.isArray(value)) {
      if (!value.length) {
        return `<tr><th>${safeLabel}</th><td>-</td></tr>`;
      }
      return value
        .map((item, idx) => {
          const indexedLabel = `${safeLabel} ${idx + 1}`;
          if (item && typeof item === "object") {
            return renderObjectRows(item, indexedLabel);
          }
          return `<tr><th>${indexedLabel}</th><td>${formatValue(item)}</td></tr>`;
        })
        .join("");
    }
    if (value && typeof value === "object") {
      return renderObjectRows(value, safeLabel);
    }
    return `<tr><th>${safeLabel}</th><td>${formatValue(value)}</td></tr>`;
  };

  const renderObjectRows = (obj, prefix = "") => {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) {
      if (prefix) {
        return `<tr><th>${prettifyKey(prefix)}</th><td>${formatValue(obj)}</td></tr>`;
      }
      return "";
    }
    return Object.entries(obj)
      .map(([key, value]) => {
        const label = prefix ? `${prefix} - ${prettifyKey(key)}` : prettifyKey(key);
        return renderValueRows(label, value);
      })
      .join("");
  };

  const buildSectionTable = (title, data) => {
    const rows = renderValueRows(title, data);
    if (!rows) {
      return `<div class="modal-section"><h4>${title}</h4><p>-</p></div>`;
    }
    return `
      <div class="modal-section">
        <h4>${title}</h4>
        <div class="table-wrap">
          <table class="sneat-table">
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
    `;
  };

  const closeAppReview = () => {
    appReviewModal.classList.remove("open");
    document.body.style.overflow = "";
  };

  appReviewButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const company = button.getAttribute("data-app-company") || "-";
      const applicationId = button.getAttribute("data-app-id") || "";
      const email = button.getAttribute("data-app-email") || "-";
      const status = button.getAttribute("data-app-status") || "pending";
      const businessType = button.getAttribute("data-app-business-type") || "-";
      const registrationCode = button.getAttribute("data-app-registration-code") || "-";
      const submittedAt = button.getAttribute("data-app-submitted") || "-";
      const reviewedAt = button.getAttribute("data-app-reviewed") || "-";
      const otherNature = button.getAttribute("data-app-other") || "-";
      let payload = {};
      let docs = [];
      try {
        const payloadB64 = button.getAttribute("data-app-payload-b64") || "";
        payload = payloadB64 ? JSON.parse(atob(payloadB64)) : {};
      } catch (error) {
        payload = {};
      }
      try {
        const docsB64 = button.getAttribute("data-app-docs-b64") || "";
        docs = docsB64 ? JSON.parse(atob(docsB64)) : [];
      } catch (error) {
        docs = [];
      }
      const payloadSections =
        payload && typeof payload === "object" && !Array.isArray(payload)
          ? Object.entries(payload).filter(([key]) => key !== "amendment_pending")
          : [];

      const amendmentPending = payload && payload.amendment_pending ? payload.amendment_pending : null;
      let amendmentHtml = "";
      if (amendmentPending && typeof amendmentPending === "object") {
        const reasons = amendmentPending.reasons || {};
        const labels = amendmentPending.labels || [];
        const reasonLines = Object.keys(reasons).length
          ? Object.entries(reasons)
              .map(([slug, reason]) => `<li><strong>${slug.replace(/_/g, " ")}</strong>: ${reason}</li>`)
              .join("")
          : labels.map((label) => `<li>${label}</li>`).join("");
        const codUrl = appReviewModal.getAttribute("data-cod-url") || "/admin-change-of-details/?status=pending";
        amendmentHtml = `
          <div class="modal-section" style="border:1px solid #e7d4b0;background:#fdf8e9;border-radius:8px;padding:12px;">
            <h4>Pending Change of Details</h4>
            <p><strong>Changes requested:</strong> ${(labels || []).join(", ") || "-"}</p>
            <p><strong>Amount paid:</strong> GHS ${Number(amendmentPending.amount_paid || 0).toFixed(2)}</p>
            <p><strong>Applicant reasons:</strong></p>
            <ul>${reasonLines || "<li>No reasons recorded.</li>"}</ul>
            <p class="mb-0"><a href="${codUrl}">Open Change Requests review page</a></p>
          </div>
        `;
      }

      const docsHtml = docs.length
        ? `<ul class="modal-upload-list">${docs
            .map((doc) => {
              const link = doc.download_url
                ? `<a class="modal-download-link" href="${doc.download_url}" target="_blank" rel="noopener noreferrer">Download</a>`
                : `<span class="modal-download-disabled">Download unavailable</span>`;
              return `<li><strong>${doc.label || "Document"}</strong><br/>File: ${doc.name || "-"}<br/>${link}</li>`;
            })
            .join("")}</ul>`
        : "<p>No registration documents found.</p>";

      appReviewBody.innerHTML = `
        <div class="modal-section">
          <h4>Application Summary</h4>
          <p><strong>Company:</strong> ${company}</p>
          <p><strong>Applicant:</strong> ${email}</p>
          <p><strong>Business Type:</strong> ${businessType || "-"}</p>
          <p><strong>Business Registration Code:</strong> ${registrationCode || "-"}</p>
          <p><strong>Status:</strong> ${status}</p>
          <p><strong>Submitted:</strong> ${submittedAt}</p>
          <p><strong>Reviewed:</strong> ${reviewedAt}</p>
          <p><strong>Others (Nature of Business):</strong> ${otherNature || "-"}</p>
        </div>
        ${amendmentHtml}
        ${payloadSections.length
          ? payloadSections.map(([sectionKey, sectionData]) => buildSectionTable(prettifyKey(sectionKey), sectionData)).join("")
          : `<div class="modal-section"><h4>Form Submission</h4><p>No form payload found.</p></div>`}
        <div class="modal-section">
          <h4>Documents Submitted</h4>
          ${docsHtml}
        </div>
      `;

      if (modalApproveApplicationId) {
        modalApproveApplicationId.value = applicationId;
      }
      if (modalRejectApplicationId) {
        modalRejectApplicationId.value = applicationId;
      }
      const modalRejectOpenBtn = document.getElementById("modalRejectOpenBtn");
      if (modalRejectOpenBtn) {
        modalRejectOpenBtn.setAttribute("data-app-id", applicationId || "");
        modalRejectOpenBtn.setAttribute("data-app-email", email || "");
        modalRejectOpenBtn.setAttribute("data-app-company", company || "");
      }

      appReviewModal.classList.add("open");
      document.body.style.overflow = "hidden";
    });
  });

  if (appReviewClose) {
    appReviewClose.addEventListener("click", closeAppReview);
  }
  appReviewModal.addEventListener("click", (event) => {
    if (event.target === appReviewModal) {
      closeAppReview();
    }
  });
}

if (appReturnModal && appReturnButtons.length > 0 && returnApplicationId) {
  const closeReturnModal = () => {
    appReturnModal.classList.remove("open");
    document.body.style.overflow = "";
  };
  appReturnButtons.forEach((button) => {
    button.addEventListener("click", () => {
      returnApplicationId.value = button.getAttribute("data-app-id") || "";
      if (returnApplicantEmail) returnApplicantEmail.value = button.getAttribute("data-app-email") || "";
      if (returnCompanyName) returnCompanyName.value = button.getAttribute("data-app-company") || "";
      if (returnReviewerMessage) returnReviewerMessage.value = "";
      appReturnModal.classList.add("open");
      document.body.style.overflow = "hidden";
    });
  });
  if (closeApplicationReturnModal) {
    closeApplicationReturnModal.addEventListener("click", closeReturnModal);
  }
  if (cancelApplicationReturnModal) {
    cancelApplicationReturnModal.addEventListener("click", closeReturnModal);
  }
  appReturnModal.addEventListener("click", (event) => {
    if (event.target === appReturnModal) {
      closeReturnModal();
    }
  });

  // Delegated fallback: ensures button works even if DOM changes after initial bind.
  document.addEventListener("click", (event) => {
    const trigger = event.target && event.target.closest ? event.target.closest("[data-open-return-modal]") : null;
    if (!trigger) return;
    returnApplicationId.value = trigger.getAttribute("data-app-id") || "";
    if (returnApplicantEmail) returnApplicantEmail.value = trigger.getAttribute("data-app-email") || "";
    if (returnCompanyName) returnCompanyName.value = trigger.getAttribute("data-app-company") || "";
    if (returnReviewerMessage) returnReviewerMessage.value = "";
    appReturnModal.classList.add("open");
    document.body.style.overflow = "hidden";
  });
}

if (appRejectModal && rejectApplicationId) {
  const closeRejectModal = () => {
    appRejectModal.classList.remove("open");
    document.body.style.overflow = "";
  };
  const openRejectModalFor = (trigger) => {
    rejectApplicationId.value = trigger.getAttribute("data-app-id") || "";
    if (rejectApplicantEmail) rejectApplicantEmail.value = trigger.getAttribute("data-app-email") || "";
    if (rejectCompanyName) rejectCompanyName.value = trigger.getAttribute("data-app-company") || "";
    if (rejectReviewerMessage) rejectReviewerMessage.value = "";
    if (appReviewModal && appReviewModal.classList.contains("open")) {
      appReviewModal.classList.remove("open");
    }
    appRejectModal.classList.add("open");
    document.body.style.overflow = "hidden";
  };
  appRejectButtons.forEach((button) => {
    button.addEventListener("click", () => openRejectModalFor(button));
  });
  if (closeApplicationRejectModal) {
    closeApplicationRejectModal.addEventListener("click", closeRejectModal);
  }
  if (cancelApplicationRejectModal) {
    cancelApplicationRejectModal.addEventListener("click", closeRejectModal);
  }
  appRejectModal.addEventListener("click", (event) => {
    if (event.target === appRejectModal) {
      closeRejectModal();
    }
  });
  document.addEventListener("click", (event) => {
    const trigger = event.target && event.target.closest ? event.target.closest("[data-open-reject-modal]") : null;
    if (!trigger) return;
    openRejectModalFor(trigger);
  });
}

if (appEditModal && appEditButtons.length > 0 && editApplicationId && editFormPayloadJson && editFormPayloadFields) {
  const closeEditModal = () => {
    appEditModal.classList.remove("open");
    document.body.style.overflow = "";
  };

  const esc = (value) =>
    String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");

  const flattenPayload = (value, path = "", rows = []) => {
    if (Array.isArray(value)) {
      if (value.length === 0) {
        rows.push({ path, value: "", valueType: "string" });
        return rows;
      }
      value.forEach((item, index) => {
        const nextPath = path ? `${path}[${index}]` : `[${index}]`;
        flattenPayload(item, nextPath, rows);
      });
      return rows;
    }
    if (value && typeof value === "object") {
      const entries = Object.entries(value);
      if (!entries.length && path) {
        rows.push({ path, value: "", valueType: "string" });
        return rows;
      }
      entries.forEach(([key, item]) => {
        const nextPath = path ? `${path}.${key}` : key;
        flattenPayload(item, nextPath, rows);
      });
      return rows;
    }
    rows.push({
      path,
      value: value === null || value === undefined ? "" : value,
      valueType: typeof value === "boolean" ? "boolean" : typeof value === "number" ? "number" : "string",
    });
    return rows;
  };

  const prettifyPath = (path) =>
    String(path || "")
      .replace(/\[(\d+)\]/g, " $1")
      .replace(/[._-]+/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .replace(/\b\w/g, (c) => c.toUpperCase());

  const renderPayloadEditor = (payloadObj) => {
    const rows = flattenPayload(payloadObj || {});
    const editableRows = rows.filter((row) => row.path);
    if (!editableRows.length) {
      editFormPayloadFields.innerHTML = `
        <h4>Application Fields</h4>
        <p class="mb-0">No structured payload found. You can still save company name/business type.</p>
      `;
      return;
    }
    const rowsHtml = editableRows
      .map((row) => {
        const checked = row.valueType === "boolean" && row.value ? "checked" : "";
        const textValue = row.valueType === "boolean" ? "" : esc(row.value);
        const inputHtml =
          row.valueType === "boolean"
            ? `<input type="checkbox" class="form-control" data-payload-path="${esc(row.path)}" data-payload-type="${row.valueType}" ${checked} />`
            : `<input type="text" class="form-control" data-payload-path="${esc(row.path)}" data-payload-type="${row.valueType}" value="${textValue}" />`;
        return `<label>${esc(prettifyPath(row.path) || row.path)}${inputHtml}</label>`;
      })
      .join("");

    editFormPayloadFields.innerHTML = `
      <h4>Application Fields</h4>
      <div class="form3-grid two-col">${rowsHtml}</div>
    `;
  };

  const parsePathTokens = (path) => {
    const tokens = [];
    const regex = /([^.\\[\\]]+)|\\[(\\d+)\\]/g;
    let match;
    while ((match = regex.exec(path || "")) !== null) {
      if (match[1] !== undefined) {
        tokens.push(match[1]);
      } else if (match[2] !== undefined) {
        tokens.push(Number(match[2]));
      }
    }
    return tokens;
  };

  const setDeepValue = (target, path, value) => {
    const tokens = parsePathTokens(path);
    if (!tokens.length) return;
    let cursor = target;
    for (let i = 0; i < tokens.length - 1; i += 1) {
      const token = tokens[i];
      const nextToken = tokens[i + 1];
      if (typeof token === "number") {
        if (!Array.isArray(cursor)) return;
        if (cursor[token] === undefined || cursor[token] === null) {
          cursor[token] = typeof nextToken === "number" ? [] : {};
        }
        cursor = cursor[token];
      } else {
        if (typeof cursor !== "object" || cursor === null) return;
        if (!(token in cursor) || cursor[token] === null || cursor[token] === undefined) {
          cursor[token] = typeof nextToken === "number" ? [] : {};
        }
        cursor = cursor[token];
      }
    }
    const lastToken = tokens[tokens.length - 1];
    if (typeof lastToken === "number") {
      if (Array.isArray(cursor)) {
        cursor[lastToken] = value;
      }
    } else if (typeof cursor === "object" && cursor !== null) {
      cursor[lastToken] = value;
    }
  };

  const buildPayloadFromEditor = () => {
    const inputs = editFormPayloadFields.querySelectorAll("[data-payload-path]");
    const payload = {};
    inputs.forEach((input) => {
      const path = input.getAttribute("data-payload-path") || "";
      const valueType = input.getAttribute("data-payload-type") || "string";
      let parsedValue;
      if (valueType === "boolean") {
        parsedValue = !!input.checked;
      } else if (valueType === "number") {
        const raw = (input.value || "").trim();
        parsedValue = raw === "" ? 0 : Number(raw);
      } else {
        parsedValue = (input.value || "").trim();
      }
      setDeepValue(payload, path, parsedValue);
    });
    return payload;
  };

  const openEditModal = (trigger) => {
    editApplicationId.value = trigger.getAttribute("data-app-id") || "";
    if (editCompanyName) editCompanyName.value = trigger.getAttribute("data-app-company") || "";
    if (editBusinessType) editBusinessType.value = trigger.getAttribute("data-app-business-type") || "";
    try {
      const payloadB64 = trigger.getAttribute("data-app-payload-b64") || "";
      const payloadObj = payloadB64 ? JSON.parse(atob(payloadB64)) : {};
      renderPayloadEditor(payloadObj);
      editFormPayloadJson.value = JSON.stringify(payloadObj);
    } catch (error) {
      renderPayloadEditor({});
      editFormPayloadJson.value = "{}";
    }
    appEditModal.classList.add("open");
    document.body.style.overflow = "hidden";
  };

  appEditButtons.forEach((button) => {
    button.addEventListener("click", () => openEditModal(button));
  });
  if (closeApplicationEditModal) {
    closeApplicationEditModal.addEventListener("click", closeEditModal);
  }
  if (cancelApplicationEditModal) {
    cancelApplicationEditModal.addEventListener("click", closeEditModal);
  }
  appEditModal.addEventListener("click", (event) => {
    if (event.target === appEditModal) closeEditModal();
  });

  const editForm = editFormPayloadJson.closest("form");
  if (editForm) {
    editForm.addEventListener("submit", () => {
      const payload = buildPayloadFromEditor();
      editFormPayloadJson.value = JSON.stringify(payload);
    });
  }
}

if (
  appEmailModal &&
  appEmailButtons.length > 0 &&
  appEmailTargetEmail &&
  appEmailCompanyName &&
  appEmailDisplay &&
  appCompanyDisplay
) {
  const closeEmailModal = () => {
    appEmailModal.classList.remove("open");
    document.body.style.overflow = "";
  };

  appEmailButtons.forEach((button) => {
    button.addEventListener("click", () => {
      const email = button.getAttribute("data-app-email") || "";
      const company = button.getAttribute("data-app-company") || "";
      appEmailTargetEmail.value = email;
      appEmailCompanyName.value = company;
      appEmailDisplay.value = email;
      appCompanyDisplay.value = company;
      if (appEmailSubject) {
        appEmailSubject.value = `Regarding your company application: ${company || "Application"}`;
      }
      if (appEmailMessage) {
        appEmailMessage.value = "";
      }

      appEmailModal.classList.add("open");
      appEmailModal.setAttribute("aria-hidden", "false");
      document.body.style.overflow = "hidden";
      if (appEmailSubject) {
        appEmailSubject.focus();
      }
    });
  });

  if (closeApplicationEmailModal) {
    closeApplicationEmailModal.addEventListener("click", closeEmailModal);
  }
  if (cancelApplicationEmailModal) {
    cancelApplicationEmailModal.addEventListener("click", closeEmailModal);
  }
  appEmailModal.addEventListener("click", (event) => {
    if (event.target === appEmailModal) {
      closeEmailModal();
    }
  });
}
