(function (global) {
  function parseJsonScript(scriptId, fallback) {
    try {
      const node = document.getElementById(scriptId);
      if (!node) return fallback;
      return JSON.parse(node.textContent || JSON.stringify(fallback));
    } catch (error) {
      return fallback;
    }
  }

  function normalizeCode(code) {
    return String(code || "").trim();
  }

  function escapeHtml(value) {
    return String(value || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function initializeIsicPicker(root) {
    const scope = root || document;
    const entries = [];
    const entriesByCode = new Map();

    function mapEntry(item) {
      return {
        code: normalizeCode(item && item.code),
        description: String((item && item.description) || "").trim(),
        keywords: String((item && item.keywords) || "").trim().toLowerCase(),
      };
    }

    // Rebuild the in-memory code list in place so every closure (search, render)
    // keeps working whether the data came from the page or a later fetch.
    function loadEntries(rawList) {
      const mapped = (Array.isArray(rawList) ? rawList : [])
        .map(mapEntry)
        .filter((item) => item.code);
      entries.length = 0;
      entriesByCode.clear();
      mapped.forEach((entry) => {
        entries.push(entry);
        entriesByCode.set(entry.code, entry);
      });
      return entries.length;
    }

    loadEntries(parseJsonScript("registerCompanyIsicEntriesData", []));

    const modal = document.getElementById("isicCodeModal");
    const searchInput = document.getElementById("isicSearchInput");
    const resultsContainer = document.getElementById("isicSearchResults");
    const saveBtn = document.getElementById("isicModalSaveBtn");
    const selectionHint = document.getElementById("isicModalSelectionHint");
    if (!modal || !searchInput || !resultsContainer) return;

    let activePickerState = null;

    function updateModalFooter(state) {
      if (!state) return;
      const count = state.selectedCodes.length;
      const max = state.maxCodes;
      if (selectionHint) {
        selectionHint.textContent = count
          ? `${count} of ${max} code${count === 1 ? "" : "s"} selected — click Save to apply.`
          : `Select up to ${max} ISIC code${max === 1 ? "" : "s"}, then save.`;
      }
      if (saveBtn) {
        saveBtn.textContent = count ? `Save ${count} Code${count === 1 ? "" : "s"}` : "Save Selection";
      }
    }

    if (window.console && console.info) {
      console.info("[ISIC picker] " + entries.length + " class codes loaded from page.");
    }
    // Self-heal: if the page shipped an empty list (e.g. a stale/cached page),
    // pull the codes straight from the server so search is never left empty.
    if (entries.length === 0) {
      if (window.console) {
        console.warn("[ISIC picker] code list empty in page — fetching from /isic-class-codes/ …");
      }
      fetch("/isic-class-codes/", { headers: { Accept: "application/json" }, credentials: "same-origin" })
        .then(function (res) { return res.ok ? res.json() : []; })
        .then(function (data) {
          var count = loadEntries(data);
          if (window.console) {
            console.info("[ISIC picker] fetched " + count + " class codes from server.");
          }
          if (modal.classList.contains("open")) {
            renderSearchResults(searchInput.value || "");
          }
        })
        .catch(function (err) {
          if (window.console) { console.error("[ISIC picker] failed to fetch code list:", err); }
        });
    }

    function closeModal() {
      modal.classList.remove("open");
      modal.setAttribute("aria-hidden", "true");
      document.body.style.overflow = "";
      activePickerState = null;
    }

    function openModalForPicker(state) {
      activePickerState = state;
      modal.classList.add("open");
      modal.setAttribute("aria-hidden", "false");
      document.body.style.overflow = "hidden";
      searchInput.value = "";
      updateModalFooter(state);
      renderSearchResults("");
      searchInput.focus();
    }

    function ensurePrimary(state) {
      if (state.primaryCode && state.selectedCodes.some((item) => item.code === state.primaryCode)) {
        return;
      }
      state.primaryCode = state.selectedCodes.length ? state.selectedCodes[0].code : "";
    }

    function syncHiddenInputs(state) {
      const selectedCodes = state.selectedCodes.map((item) => item.code);
      state.jsonInput.value = JSON.stringify(selectedCodes);
      state.primaryInput.value = state.primaryCode || "";

      state.legacyFields.forEach((fieldName, index) => {
        const input = state.legacyInputs.get(fieldName);
        if (!input) return;
        if (fieldName === "isic_code") {
          input.value = state.primaryCode || selectedCodes[0] || "";
        } else {
          input.value = selectedCodes[index] || "";
        }
      });
    }

    function renderSelected(state) {
      const listEl = state.selectedListEl;
      if (!listEl) return;
      listEl.innerHTML = "";

      if (!state.selectedCodes.length) {
        const empty = document.createElement("p");
        empty.className = "form3-isic-empty";
        empty.textContent = "No ISIC code selected yet.";
        listEl.appendChild(empty);
        syncHiddenInputs(state);
        updateModalFooter(state);
        return;
      }

      state.selectedCodes.forEach((entry) => {
        const row = document.createElement("div");
        row.className = "form3-isic-selected-item";

        const label = document.createElement("div");
        label.className = "form3-isic-selected-meta";
        label.innerHTML = `<strong>${entry.code}</strong><span>${entry.description || "-"}</span>`;

        const actions = document.createElement("div");
        actions.className = "form3-isic-selected-actions";

        const primaryLabel = document.createElement("label");
        primaryLabel.className = "form3-isic-primary-label";
        const primaryRadio = document.createElement("input");
        primaryRadio.type = "radio";
        primaryRadio.name = `${state.primaryField}_primary_radio`;
        primaryRadio.checked = entry.code === state.primaryCode;
        primaryRadio.addEventListener("change", function () {
          state.primaryCode = entry.code;
          syncHiddenInputs(state);
          renderSelected(state);
        });
        primaryLabel.appendChild(primaryRadio);
        primaryLabel.append("Primary");

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "form3-isic-remove-btn";
        removeBtn.textContent = "Remove";
        removeBtn.addEventListener("click", function () {
          state.selectedCodes = state.selectedCodes.filter((item) => item.code !== entry.code);
          ensurePrimary(state);
          syncHiddenInputs(state);
          renderSelected(state);
          if (activePickerState && activePickerState.id === state.id) {
            renderSearchResults(searchInput.value || "");
          }
        });

        actions.appendChild(primaryLabel);
        actions.appendChild(removeBtn);
        row.appendChild(label);
        row.appendChild(actions);
        listEl.appendChild(row);
      });

      syncHiddenInputs(state);
      updateModalFooter(state);
    }

    // Grammatical noise words — ignored so they neither inflate coverage nor are
    // required to match (otherwise "raising of poultry" would demand "of").
    const STOP_WORDS = new Set([
      "and", "or", "of", "the", "for", "in", "to", "a", "an", "with", "on",
      "by", "at", "as", "is", "are", "be", "from", "into", "its", "etc",
    ]);

    function scoreWord(word, code, description, keywords, keywordsPadded) {
      // Best single signal for this word: code > class wording > activity keyword.
      if (code === word) return 500;
      if (code.startsWith(word)) return 320;

      let best = 0;
      if (code.includes(word)) best = 160;

      if (description.startsWith(word)) best = Math.max(best, 180);
      else if (description.includes(` ${word}`)) best = Math.max(best, 130);
      else if (description.includes(word)) best = Math.max(best, 80);

      if (keywordsPadded) {
        if (keywordsPadded.includes(` ${word} `)) best = Math.max(best, 60);
        else if (keywords.includes(word)) best = Math.max(best, 30);
      }
      return best;
    }

    function scoreEntry(entry, queryText) {
      const q = queryText.trim().toLowerCase();
      if (!q) return 1;
      const code = (entry.code || "").toLowerCase();
      const description = (entry.description || "").toLowerCase();
      const keywords = entry.keywords || "";
      const keywordsPadded = keywords ? ` ${keywords} ` : "";

      const allWords = q.split(/\s+/).filter(Boolean);
      const words = allWords.filter((word) => !STOP_WORDS.has(word));
      // A query of only stop words (or empty) matches everything.
      if (!words.length) return 1;

      // Coverage-first ranking: an entry that matches MORE of the query words always
      // ranks above one that matches fewer, with per-word relevance breaking ties.
      // We never hard-fail on a single unmatched word, so multi-word natural-language
      // queries ("software development") still surface the closest classes instead of
      // returning nothing.
      let matchedWords = 0;
      let relevance = 0;
      for (const word of words) {
        const wordScore = scoreWord(word, code, description, keywords, keywordsPadded);
        if (wordScore > 0) {
          matchedWords += 1;
          relevance += wordScore;
        }
      }
      if (matchedWords === 0) return -1;
      return matchedWords * 100000 + relevance;
    }

    function highlightMatch(text, queryText) {
      const q = String(queryText || "").trim();
      if (!q) return escapeHtml(text);
      const escaped = escapeHtml(text);
      try {
        const pattern = q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const regex = new RegExp(`(${pattern})`, "ig");
        return escaped.replace(regex, "<mark>$1</mark>");
      } catch (error) {
        return escaped;
      }
    }

    const resultCountEl = document.getElementById("isicSearchResultCount");

    function filterEntries(query) {
      const q = String(query || "").trim().toLowerCase();
      if (!q) {
        return entries.slice().sort((a, b) => a.code.localeCompare(b.code));
      }
      return entries
        .map((entry) => ({ entry, score: scoreEntry(entry, q) }))
        .filter((item) => item.score >= 0)
        .sort((a, b) => b.score - a.score || a.entry.code.localeCompare(b.entry.code))
        .map((item) => item.entry);
    }

    function updateResultCount(query, shown, total) {
      if (!resultCountEl) return;
      const q = String(query || "").trim();
      if (!total) {
        resultCountEl.textContent = "No ISIC codes loaded.";
        return;
      }
      if (!q) {
        resultCountEl.textContent = `Showing all ${shown} ISIC class codes. Scroll or search to narrow down.`;
        return;
      }
      resultCountEl.textContent =
        shown === total
          ? `Showing all ${shown} matching codes.`
          : `Showing ${shown} of ${total} codes (${shown} match your search).`;
    }

    function renderSearchResults(query) {
      const state = activePickerState;
      if (!state) return;
      const q = String(query || "").trim().toLowerCase();
      const filtered = filterEntries(query);

      resultsContainer.innerHTML = "";
      updateResultCount(query, filtered.length, entries.length);

      if (!filtered.length) {
        const empty = document.createElement("p");
        empty.className = "form3-isic-empty";
        empty.textContent = entries.length
          ? "No matching ISIC codes found. Try a shorter search term or browse the full list."
          : "ISIC code list is still loading. Please wait a moment and try again.";
        resultsContainer.appendChild(empty);
        return;
      }

      const table = document.createElement("table");
      table.className = "form3-isic-results-table";
      table.innerHTML = "<thead><tr><th></th><th>Code</th><th>Description</th></tr></thead>";
      const tbody = document.createElement("tbody");

      filtered.forEach((entry) => {
        const row = document.createElement("tr");
        const selected = state.selectedCodes.some((item) => item.code === entry.code);
        row.innerHTML = `<td></td><td>${highlightMatch(entry.code, q)}</td><td>${highlightMatch(entry.description || "-", q)}</td>`;
        const checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.checked = selected;
        checkbox.addEventListener("change", function () {
          const alreadySelected = state.selectedCodes.some((item) => item.code === entry.code);
          if (checkbox.checked && !alreadySelected) {
            if (state.selectedCodes.length >= state.maxCodes) {
              checkbox.checked = false;
              return;
            }
            state.selectedCodes.push(entry);
          } else if (!checkbox.checked && alreadySelected) {
            state.selectedCodes = state.selectedCodes.filter((item) => item.code !== entry.code);
          }
          ensurePrimary(state);
          renderSelected(state);
        });
        row.children[0].appendChild(checkbox);
        tbody.appendChild(row);
      });

      table.appendChild(tbody);
      resultsContainer.appendChild(table);
      if (activePickerState) {
        updateModalFooter(activePickerState);
      }
    }

    let renderSearchTimer = null;
    function scheduleRenderSearchResults(query) {
      if (renderSearchTimer) {
        clearTimeout(renderSearchTimer);
      }
      renderSearchTimer = setTimeout(function () {
        renderSearchTimer = null;
        renderSearchResults(query);
      }, 120);
    }

    const pickerNodes = scope.querySelectorAll("[data-isic-picker]");
    pickerNodes.forEach((pickerNode, index) => {
      if (pickerNode.getAttribute("data-isic-bound") === "true") return;
      const jsonField = pickerNode.getAttribute("data-json-field") || "";
      const primaryField = pickerNode.getAttribute("data-primary-field") || "";
      const legacyFields = (pickerNode.getAttribute("data-legacy-fields") || "")
        .split(",")
        .map((name) => name.trim())
        .filter(Boolean);
      const maxCodes = Math.max(1, Number(pickerNode.getAttribute("data-max-codes") || "3"));
      const jsonInput = pickerNode.querySelector("[data-isic-json-input]");
      const primaryInput = pickerNode.querySelector("[data-isic-primary-input]");
      const selectedListEl = pickerNode.querySelector("[data-isic-selected-list]");
      const openBtn = pickerNode.querySelector("[data-isic-open-btn]");
      if (!jsonInput || !primaryInput || !selectedListEl || !openBtn || !jsonField || !primaryField) return;

      const legacyInputs = new Map();
      legacyFields.forEach((fieldName) => {
        const input = pickerNode.querySelector(`[name="${fieldName}"]`);
        if (input) legacyInputs.set(fieldName, input);
      });

      const fromJson = _safeParseCodes(jsonInput.value);
      const selectedCodes = [];
      const seen = new Set();
      fromJson.forEach((code) => {
        const normalized = normalizeCode(code);
        if (!normalized || seen.has(normalized)) return;
        seen.add(normalized);
        selectedCodes.push(entriesByCode.get(normalized) || { code: normalized, description: "" });
      });
      legacyFields.forEach((fieldName) => {
        const input = legacyInputs.get(fieldName);
        const value = normalizeCode(input ? input.value : "");
        if (!value || seen.has(value)) return;
        seen.add(value);
        selectedCodes.push(entriesByCode.get(value) || { code: value, description: "" });
      });

      const state = {
        id: `${jsonField}_${index}`,
        jsonField,
        primaryField,
        maxCodes,
        jsonInput,
        primaryInput,
        selectedListEl,
        legacyFields,
        legacyInputs,
        selectedCodes: selectedCodes.slice(0, maxCodes),
        primaryCode: normalizeCode(primaryInput.value || ""),
      };

      ensurePrimary(state);
      renderSelected(state);
      const quickSearchInput = document.createElement("input");
      quickSearchInput.type = "search";
      quickSearchInput.className = "form3-isic-quick-search";
      quickSearchInput.placeholder = "Start typing ISIC code or activity name...";
      quickSearchInput.setAttribute("autocomplete", "off");
      quickSearchInput.addEventListener("focus", function () {
        openModalForPicker(state);
      });
      quickSearchInput.addEventListener("input", function () {
        if (!modal.classList.contains("open") || !activePickerState || activePickerState.id !== state.id) {
          openModalForPicker(state);
        }
        const nextValue = quickSearchInput.value || "";
        searchInput.value = nextValue;
        renderSearchResults(nextValue);
      });
      openBtn.insertAdjacentElement("beforebegin", quickSearchInput);
      pickerNode.setAttribute("data-isic-bound", "true");
      openBtn.addEventListener("click", function () {
        openModalForPicker(state);
      });
    });

    function _safeParseCodes(value) {
      const raw = normalizeCode(value);
      if (!raw) return [];
      try {
        const parsed = JSON.parse(raw);
        return Array.isArray(parsed) ? parsed.map((item) => normalizeCode(item && item.code ? item.code : item)).filter(Boolean) : [];
      } catch (error) {
        return [];
      }
    }

    modal.querySelectorAll("[data-isic-modal-close]").forEach((closeBtn) => {
      closeBtn.addEventListener("click", closeModal);
    });
    modal.addEventListener("click", function (event) {
      if (event.target === modal) closeModal();
    });
    searchInput.addEventListener("input", function () {
      scheduleRenderSearchResults(searchInput.value || "");
    });
  }

  global.initRegisterCompanyIsicPicker = initializeIsicPicker;
})(window);
