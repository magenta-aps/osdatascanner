(($) => {
  // Options marked data-action (like "Create new …") will be seen as actions instead of choices:
  const isAction = (data) =>
    data.element instanceof HTMLOptionElement && "action" in data.element.dataset;
  const defaultMatcher = $.fn.select2.defaults.defaults.matcher;

  const { amd } = $.fn.select2;
  const { Decorate } = amd.require("select2/utils");
  const decorate = (...names) => names
    .map((name) => amd.require(`select2/${name}`))
    .reduce((base, decorator) => Decorate(base, decorator));
  const searchInListAdapters = {
    selectionAdapter: decorate("selection/multiple", "selection/placeholder", "selection/eventRelay"),
    dropdownAdapter: decorate("dropdown", "dropdown/search", "dropdown/attachBody"),
  };

  htmx.onLoad((elt) => {
    // Initiate Select2 on the selects in what htmx just loaded (the whole page on the first
    // load), skipping those already set up (select2 marks them select2-hidden-accessible):
    const $selects = $(elt)
      .find("select.select2")
      .addBack("select.select2")
      .not(".select2-hidden-accessible")
      .each(function () {
        const $dialog = $(this).closest("dialog");

        // A select whose options have data-parent is shown as a tree:
        const select = this;
        const options = Array.from(select.options);
        const isTree = options.some((option) => "parent" in option.dataset);
        const optionOf = new Map(options.map((option) => [option.value, option]));
        const children = new Map();
        options.forEach((option) => {
          const parent = option.dataset.parent || "";
          children.set(parent, [...(children.get(parent) || []), option]);
        });
        const childrenOf = (value) => children.get(value) || [];
        const below = (value) => childrenOf(value)
          .flatMap((option) => [option, ...below(option.value)]);
        const above = (value) => {
          const parent = optionOf.get(optionOf.get(value).dataset.parent);
          return parent ? [parent, ...above(parent.value)] : [];
        };
        // The list opens down to the topmost chosen unit of each branch:
        const expanded = new Set(options
          .filter((option) => option.selected && !(optionOf.get(option.dataset.parent) || {}).selected)
          .flatMap((option) => above(option.value).map((parent) => parent.value)));
        const isCollapsed = (value) => above(value).some((parent) => !expanded.has(parent.value));
        const isSearching = () => Boolean($(select).data("select2").$dropdown[0]
          .querySelector(".select2-search__field").value.trim());
        const showState = (li) => {
          const { value } = li.dataset;
          // A search shows every match, also those in closed levels. Rows that aren't shown go
          // without aria-selected, as select2's arrow keys move through every row that has it:
          const hidden = isCollapsed(value) && !isSearching();
          if (hidden) {
            li.removeAttribute("aria-selected");
          } else {
            li.setAttribute("aria-selected", optionOf.get(value).selected);
          }
          li.classList.toggle("select2-results__option--collapsed", hidden);
          li.classList.toggle("select2-results__option--expanded", expanded.has(value));
          li.classList.toggle("select2-results__option--mixed",
            below(value).some((unit) => unit.selected !== optionOf.get(value).selected));
        };
        // select2 only updates the option that was clicked, so the rest are updated here:
        const refreshTree = () => {
          $(select).data("select2").$dropdown[0]
            .querySelectorAll(".select2-results__option[data-value]")
            .forEach((li) => showState(li));
        };
        const toggleBranch = (value) => {
          if (expanded.has(value)) {
            expanded.delete(value);
          } else {
            expanded.add(value);
          }
          refreshTree();
        };

        $(this).select2({
          // Inside a modal, the dropdown has to be part of the <dialog>, or the modal covers it:
          ...($dialog.length ? { dropdownParent: $dialog } : {}),
          placeholder: gettext("Choose"),
          // A multi-select stays open, as several options are usually chosen in one go:
          ...(this.multiple ? { ...searchInListAdapters, closeOnSelect: false } : {}),
          // Chosen options first (a tree keeps its own order):
          ...("selectedFirst" in this.dataset || (this.multiple && !isTree) ? {
            sorter: (results) => [
              ...results.filter((data) => data.element.selected),
              ...results.filter((data) => !data.element.selected),
            ],
          } : {}),
          matcher: (params, data) => (isAction(data) ? data : defaultMatcher(params, data)),
          templateResult: (data, container) => {
            if (isAction(data)) {
              container.classList.add("select2-results__option--action");
            }
            if (!select.multiple || !(data.element instanceof HTMLOptionElement)) {
              return data.text;
            }

            const check = document.createElement("span");
            check.className = "select2-results__check";

            const label = document.createElement("span");
            label.className = "select2-results__label";

            if (isTree) {
              const { value, dataset } = data.element;

              const toggle = document.createElement("span");
              toggle.className = "select2-results__tree-toggle";
              if (childrenOf(value).length) {
                toggle.classList.add("select2-results__tree-toggle--branch");
                toggle.addEventListener("mouseup", (e) => {
                  e.stopPropagation();
                  e.preventDefault();
                  toggleBranch(value);
                });
              }

              label.style.paddingInlineStart = `${Number(dataset.depth || 0) * 1.25}rem`;
              label.append(toggle);

              container.dataset.value = value;
              showState(container);
            }

            label.append(check, data.text);
            return label;
          },
          // select2's own messages are only in English:
          language: { noResults: () => gettext("No results found") },
        });

        // Messages for when there's nothing to choose:
        const inst = $(this).data("select2");
        const { emptyMessage, emptyNote } = this.dataset;
        const row = (className, text) => {
          const li = document.createElement("li");
          li.className = `select2-results__option ${className}`;
          li.textContent = text;
          return li;
        };

        // Highlight nothing, and tell screen readers so:
        const clearHighlight = () => {
          inst.$dropdown[0]
            .querySelectorAll(".select2-results__option--highlighted")
            .forEach((option) => option.classList.remove("select2-results__option--highlighted"));
          inst.$dropdown[0]
            .querySelector(".select2-search__field")
            .removeAttribute("aria-activedescendant");
          inst.$container[0]
            .querySelector(".select2-selection")
            .removeAttribute("aria-activedescendant");
        };

        // An action is only highlighted while the mouse is on it (or the keyboard has moved to it):
        inst.$dropdown[0].addEventListener("mouseout", (e) => {
          const action = e.target.closest(".select2-results__option--action");
          if (action && !action.contains(e.relatedTarget)) {
            clearHighlight();
          }
        });

        inst.on("results:all", ({ data, query }) => {
          const list = inst.$dropdown[0].querySelector(".select2-results__options");
          const searching = Boolean((query.term || "").trim());

          // Like a native select, highlight nothing on open when nothing is chosen, and never
          // highlight an action unless the user goes to it:
          const highlighted = list.querySelector(".select2-results__option--highlighted");
          if (!this.multiple && highlighted && (
            highlighted.classList.contains("select2-results__option--action") ||
            (!searching && !list.querySelector('[aria-selected="true"]'))
          )) {
            clearHighlight();
          }

          // Unlike select2, start at the top with nothing highlighted, as the checkboxes show what's chosen:
          if (this.multiple && !searching) {
            clearHighlight();
            list.scrollTop = 0;
          }

          // The placeholder's empty option is in the results too, though select2 doesn't show it:
          if (data.results.some((result) => !isAction(result) && result.id !== "")) {
            return;
          }

          if (searching) {
            // Actions match every search, so select2 doesn't say "No results found" itself:
            if (data.results.some(isAction)) {
              const message = row(
                "select2-results__message",
                inst.options.get("translations").get("noResults")()
              );
              message.setAttribute("role", "alert");
              message.setAttribute("aria-live", "assertive");
              list.prepend(message);
            }
          } else if (emptyMessage) {
            // No options at all: show the select's own message (and note) instead of the search:
            list.querySelectorAll(".select2-results__message").forEach((own) => own.remove());
            const message = row("select2-results__message", emptyMessage);
            list.prepend(message);
            if (emptyNote) {
              message.after(row("select2-results__note", emptyNote));
            }
            // select2's own class for a search field it doesn't show:
            inst.$dropdown[0]
              .querySelector(".select2-search--dropdown")
              .classList.add("select2-search--hide");
          }
        });

        // The list is attached to <body>, so mark it for styling:
        inst.$dropdown[0]
          .querySelector(".select2-dropdown")
          .classList.add(this.multiple ? "select2-dropdown--multiple" : "select2-dropdown--single");

        if (this.multiple) {
          // Enter chooses or removes the highlighted option like a click (select2's own Enter can't
          // remove one). In a tree, without a search, → and ← open and close the highlighted level:
          inst.$dropdown[0].addEventListener("keydown", (e) => {
            const highlighted = inst.$dropdown[0]
              .querySelector(".select2-results__option--highlighted");
            if (!inst.isOpen() || !highlighted) {
              return;
            }
            if (e.key === "Enter") {
              e.preventDefault();
              e.stopPropagation();
              inst.trigger("results:toggle", {});
              return;
            }
            const { value } = highlighted.dataset;
            if (isTree && ["ArrowRight", "ArrowLeft"].includes(e.key) && !e.target.value &&
              childrenOf(value).length && expanded.has(value) === (e.key === "ArrowLeft")) {
              e.preventDefault();
              toggleBranch(value);
            }
          }, true);

          // select2 searches again on keyups its keydown didn't handle, resetting the highlight or
          // opening the list. These keys never change the search:
          inst.$dropdown[0].addEventListener("keyup", (e) => {
            if (["Enter", "ArrowRight", "ArrowLeft"].includes(e.key)) {
              e.stopPropagation();
            }
          }, true);
        }

        // A "Clear" button (instead of select2's own, which can't be reached by keyboard). Only in
        // form fields, where it's styled:
        if (this.multiple && select.closest(".form-widget")) {
          const clear = document.createElement("button");
          clear.type = "button";
          clear.className = "button button--transparent-button select2-unselect-all";
          clear.textContent = gettext("Clear");
          clear.title = gettext("Deselect all");
          clear.addEventListener("click", () => {
            options.forEach((option) => {
              option.selected = false;
            });
            $(select).trigger("change.select2");
            // The open list's checkboxes would still show the old choices:
            inst.close();
            inst.$container[0].querySelector(".select2-selection").focus();
          });
          inst.$container[0].append(clear);
          // So the chips leave room for the button, whatever its text:
          new ResizeObserver(() => {
            inst.$container[0].style.setProperty("--clear-width", `${clear.offsetWidth}px`);
          }).observe(clear);
          const showClear = () => {
            clear.hidden = !options.some((option) => option.selected);
            clear.disabled = select.disabled;
          };
          $(select).on("change.select2", showClear);
          inst.on("enable", showClear);
          inst.on("disable", showClear);
          showClear();
        }

        if (isTree) {
          // Choosing an option also chooses (and shows) the ones below it:
          $(select).on("select2:select", (e) => {
            const { id } = e.params.data;
            below(id).forEach((option) => {
              option.selected = true;
            });
            [id, ...below(id).map((option) => option.value)]
              .filter((value) => childrenOf(value).length)
              .forEach((value) => expanded.add(value));
            $(select).trigger("change.select2");
            refreshTree();
          });

          $(select).on("select2:unselect", (e) => {
            const { id } = e.params.data;
            below(id).forEach((option) => {
              option.selected = false;
            });
            $(select).trigger("change.select2");
            refreshTree();
          });
        }

        // Remove old classes so each dropdown opening picks a direction with a fresh assessment:
        inst.on("close", () => {
          inst.$dropdown[0]
            .querySelector(".select2-dropdown")
            .classList.remove("select2-dropdown--above", "select2-dropdown--below");
          inst.$container[0].classList.remove("select2-container--above", "select2-container--below");
        });
      });

    // Translations:
    const SEARCH_LABEL = gettext("Search");
    const REMOVE_TITLE = gettext("Deselect");

    // Helper to apply the "remove selection"-button tooltip:
    function addRemoveTooltip(inst) {
      inst.$container
        .find("span.select2-selection__choice__remove")
        .attr("title", REMOVE_TITLE);
    }

    // Any pre-rendered "remove selection"-buttons:
    $selects.each(function () {
      addRemoveTooltip($(this).data("select2"));
    });

    $selects.on("select2:open", function () {
      const inst = $(this).data("select2");

      // select2's search field has no label of its own, only the search icon:
      inst.$dropdown
        .find(".select2-search__field")
        .attr("aria-label", SEARCH_LABEL);

      // Also reapply "remove selection"-button tooltips in case dropdown rendering touched them:
      addRemoveTooltip(inst);
    });

    // Choosing an action fires a native "select2-action" event instead, so other listeners don't
    // need jQuery:
    $selects.on("select2:selecting", function (e) {
      const data = e.params.args.data;
      if (!isAction(data)) {
        return;
      }
      e.preventDefault();
      $(this).select2("close");
      this.dispatchEvent(new CustomEvent("select2-action", {
        bubbles: true,
        detail: { option: data.element },
      }));
    });

    // After each select/unselect, reapply "remove selection"-button tooltips:
    $selects.on("select2:select select2:unselect", function () {
      addRemoveTooltip($(this).data("select2"));
    });
  });
})(jQuery);
