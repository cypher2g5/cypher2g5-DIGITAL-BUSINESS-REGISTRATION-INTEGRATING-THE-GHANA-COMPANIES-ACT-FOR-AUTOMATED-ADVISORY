(function (global) {
  // Bundled country list — no external API, so it always loads instantly and
  // never fails (the old restcountries.com fetch was unreliable). Ghana is
  // pinned to the top; the rest stay alphabetical.
  const PINNED_COUNTRIES = ["Ghana"];
  const PINNED_NATIONALITIES = ["Ghanaian"];

  const COUNTRY_NAMES = [
    "Afghanistan", "Albania", "Algeria", "Andorra", "Angola", "Antigua and Barbuda",
    "Argentina", "Armenia", "Australia", "Austria", "Azerbaijan", "Bahamas", "Bahrain",
    "Bangladesh", "Barbados", "Belarus", "Belgium", "Belize", "Benin", "Bhutan", "Bolivia",
    "Bosnia and Herzegovina", "Botswana", "Brazil", "Brunei", "Bulgaria", "Burkina Faso",
    "Burundi", "Cabo Verde", "Cambodia", "Cameroon", "Canada", "Central African Republic",
    "Chad", "Chile", "China", "Colombia", "Comoros", "Congo (Democratic Republic)",
    "Congo (Republic)", "Costa Rica", "Côte d'Ivoire", "Croatia", "Cuba", "Cyprus",
    "Czechia", "Denmark", "Djibouti", "Dominica", "Dominican Republic", "Ecuador", "Egypt",
    "El Salvador", "Equatorial Guinea", "Eritrea", "Estonia", "Eswatini", "Ethiopia", "Fiji",
    "Finland", "France", "Gabon", "Gambia", "Georgia", "Germany", "Ghana", "Greece",
    "Grenada", "Guatemala", "Guinea", "Guinea-Bissau", "Guyana", "Haiti", "Honduras",
    "Hungary", "Iceland", "India", "Indonesia", "Iran", "Iraq", "Ireland", "Israel", "Italy",
    "Jamaica", "Japan", "Jordan", "Kazakhstan", "Kenya", "Kiribati", "Kosovo", "Kuwait",
    "Kyrgyzstan", "Laos", "Latvia", "Lebanon", "Lesotho", "Liberia", "Libya", "Liechtenstein",
    "Lithuania", "Luxembourg", "Madagascar", "Malawi", "Malaysia", "Maldives", "Mali", "Malta",
    "Marshall Islands", "Mauritania", "Mauritius", "Mexico", "Micronesia", "Moldova", "Monaco",
    "Mongolia", "Montenegro", "Morocco", "Mozambique", "Myanmar", "Namibia", "Nauru", "Nepal",
    "Netherlands", "New Zealand", "Nicaragua", "Niger", "Nigeria", "North Korea",
    "North Macedonia", "Norway", "Oman", "Pakistan", "Palau", "Palestine", "Panama",
    "Papua New Guinea", "Paraguay", "Peru", "Philippines", "Poland", "Portugal", "Qatar",
    "Romania", "Russia", "Rwanda", "Saint Kitts and Nevis", "Saint Lucia",
    "Saint Vincent and the Grenadines", "Samoa", "San Marino", "Sao Tome and Principe",
    "Saudi Arabia", "Senegal", "Serbia", "Seychelles", "Sierra Leone", "Singapore", "Slovakia",
    "Slovenia", "Solomon Islands", "Somalia", "South Africa", "South Korea", "South Sudan",
    "Spain", "Sri Lanka", "Sudan", "Suriname", "Sweden", "Switzerland", "Syria", "Taiwan",
    "Tajikistan", "Tanzania", "Thailand", "Timor-Leste", "Togo", "Tonga",
    "Trinidad and Tobago", "Tunisia", "Turkey", "Turkmenistan", "Tuvalu", "Uganda", "Ukraine",
    "United Arab Emirates", "United Kingdom", "United States", "Uruguay", "Uzbekistan",
    "Vanuatu", "Vatican City", "Venezuela", "Vietnam", "Yemen", "Zambia", "Zimbabwe",
  ];

  const NATIONALITY_FALLBACK = [
    "Ghanaian", "Nigerian", "British", "American", "French", "German", "Chinese", "Indian",
    "South African", "Ivorian", "Togolese", "Burkinabe", "Beninese", "Liberian",
    "Sierra Leonean", "Gambian", "Cameroonian", "Kenyan", "Canadian", "Australian",
  ];

  let nationalityFetchPromise = null;

  function orderPinnedNames(names, pinned) {
    const remaining = names.slice();
    const ordered = [];
    pinned.forEach((name) => {
      const index = remaining.indexOf(name);
      if (index > -1) {
        ordered.push(name);
        remaining.splice(index, 1);
      }
    });
    return ordered.concat(remaining);
  }

  function fillCountrySelect(selectEl, names) {
    const savedValue = selectEl.value;
    const draftValue = selectEl.getAttribute("data-country-value") || "";
    const defaultValue = selectEl.getAttribute("data-country-default") || "";
    const placeholder = selectEl.getAttribute("data-placeholder") || "Select country";

    selectEl.innerHTML = "";
    const placeholderOption = document.createElement("option");
    placeholderOption.value = "";
    placeholderOption.textContent = placeholder;
    selectEl.appendChild(placeholderOption);

    names.forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      selectEl.appendChild(option);
    });

    const preferred = savedValue || draftValue || defaultValue;
    if (preferred && names.includes(preferred)) {
      selectEl.value = preferred;
    }
    selectEl.removeAttribute("data-country-value");
  }

  function fillNationalitySelect(selectEl, names) {
    const savedValue = selectEl.value;
    const draftValue = selectEl.getAttribute("data-nationality-value") || "";
    const defaultValue = selectEl.getAttribute("data-nationality-default") || "";
    const placeholder = selectEl.getAttribute("data-placeholder") || "Select nationality";

    selectEl.innerHTML = "";
    const placeholderOption = document.createElement("option");
    placeholderOption.value = "";
    placeholderOption.textContent = placeholder;
    selectEl.appendChild(placeholderOption);

    names.forEach((name) => {
      const option = document.createElement("option");
      option.value = name;
      option.textContent = name;
      selectEl.appendChild(option);
    });

    const preferred = savedValue || draftValue || defaultValue;
    if (preferred) {
      if (names.includes(preferred)) {
        selectEl.value = preferred;
      } else {
        const customOption = document.createElement("option");
        customOption.value = preferred;
        customOption.textContent = preferred;
        selectEl.appendChild(customOption);
        selectEl.value = preferred;
      }
    }
    selectEl.removeAttribute("data-nationality-value");
  }

  function fetchNationalityList() {
    if (!nationalityFetchPromise) {
      nationalityFetchPromise = fetch("/nationalities/", {
        headers: { Accept: "application/json" },
        credentials: "same-origin",
      })
        .then((response) => {
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          return response.json();
        })
        .then((payload) => {
          if (!Array.isArray(payload) || payload.length < 20) {
            throw new Error("Nationality list too short");
          }
          return payload.map((item) => String(item || "").trim()).filter(Boolean);
        })
        .catch(() => NATIONALITY_FALLBACK.slice());
    }
    return nationalityFetchPromise;
  }

  function populateCountrySelects(root) {
    const scope = root || document;
    const selects = scope.querySelectorAll("select[data-country-select]");
    if (!selects.length) return Promise.resolve();

    const names = orderPinnedNames(
      COUNTRY_NAMES.slice().sort((a, b) => a.localeCompare(b)),
      PINNED_COUNTRIES
    );
    selects.forEach((selectEl) => fillCountrySelect(selectEl, names));
    return Promise.resolve(names);
  }

  function populateNationalitySelects(root) {
    const scope = root || document;
    const selects = scope.querySelectorAll("select[data-nationality-select]");
    if (!selects.length) return Promise.resolve();

    return fetchNationalityList().then((names) => {
      const ordered = orderPinnedNames(
        names.slice().sort((a, b) => a.localeCompare(b)),
        PINNED_NATIONALITIES
      );
      selects.forEach((selectEl) => fillNationalitySelect(selectEl, ordered));
      return ordered;
    });
  }

  global.populateCountrySelects = populateCountrySelects;
  global.populateNationalitySelects = populateNationalitySelects;
})(window);
