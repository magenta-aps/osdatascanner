# Modal dialogs

## Overview

The modal dialog is the shared component for all modals going forward (older modals will be converted to it over time). It is built on the native `<dialog>` element and gives every modal the same structure:

* **Header:** title, optional subtitle and a close (✕) button.
* **Body:** the modal's own content.
* **Footer:** a "Cancel" button and exactly one action button.

Use it for dialogs that require the user's attention or a decision, e.g. creating something, editing settings, or confirming an action that can't be undone.


!!! note
    Don't replace browser confirm boxes with this component yet. It's still unclear whether the component needs extra work to support them, or whether confirm boxes need a dedicated component.


## Anatomy

![Anatomy of the modal dialog, shown with the grant modal](images/modal-dialog-anatomy.svg)

| #  | Part             | Provided by                     | Block / variable                            | Class                     |
| -: | ---------------- | ------------------------------- | ------------------------------------------- | ------------------------- |
| 1  | Container        | Component                       | `modal_modifier` <br/> (width)              | `.modal-dialog`           |
| 2  | Header           | Component                       | –                                           | `.modal-dialog__header`   |
| 3  | Title            | Modal template <br/> (required) | `modal_title`                               | `.header__title`          |
| 4  | Close button (✕) | Component                       | `close_label` <br/> (label, required)       | –                         |
| 5  | Subtitle         | Modal template <br/> (optional) | `modal_subtitle` <br/> (plain text)         | `.header__subtitle`       |
| 6  | Body             | Modal template <br/> (required) | `modal_body`                                | `.modal-dialog__body`     |
| 7  | Footer           | Component                       | –                                           | `.modal-dialog__footer`   |
| 8  | Cancel button    | Component                       | `modal_cancel_label` <br/> (text, optional) | –                         |
| 9  | Action button    | Component                       | `modal_action_label` <br/> (text, required) <br/> `modal_action_attrs` <br/> (attributes) | –                         |
| 10 | Backdrop         | Component                       | –                                           | `.modal-dialog::backdrop` |


## Example

Create a template that extends the component. This is a shortened version of the grant modal:

``` html
{% extends "components/feedback/modals/modal-dialog.html" %}

{% load i18n %}

{% block modal_attrs %}data-open-on-load{% endblock %}

{% block modal_modifier %}modal-dialog--create-grant{% endblock %}

{% block modal_title %}
  {% trans "create grant"|capfirst %}
{% endblock %}

{% block modal_body %}
  <form id="{{ modal_id }}-form" class="form--new" hx-post="{{ request.path }}">
    {% csrf_token %}
    ...
  </form>
{% endblock modal_body %}

{% block modal_action_attrs %}type="submit" form="{{ modal_id }}-form"{% endblock %}

{% block modal_action_label %}{% trans "create"|capfirst %}{% endblock %}
```

The grant modal is inserted by htmx, so it opens itself with `data-open-on-load`. See [Opening the modal](#opening-the-modal) for how to open a modal from a button instead.

Then render it with the two required context variables, `modal_id` and `close_label`. There are two ways to do this.

**Include it in a page**, as the release-results modal (`modal__distribute-results.html`) does in `report_content--undistributed.html`:

``` html
{% translate "Close the window without releasing results." as close_label %}
{% include "components/modals/modal__distribute-results.html" with modal_id="distribute-results-modal" close_label=close_label %}
```

**Render it from a view**, as the grant modal does in `GrantModalMixin` (`grant_mixin.py`). The view uses the modal as its template and adds the variables to the context:

``` python
context |= {
    "modal_id": self.modal_id,
    "close_label": _("Close without saving the grant."),
    ...
}
```


## Reference

### Context variables

| Variable      | Required | Description                                                                                                  |
| ------------- | :------: | ------------------------------------------------------------------------------------------------------------ |
| `modal_id`    | Yes      | Id of the `<dialog>`. Also used for the title's id and, by convention, <br/> the form's id (`{{ modal_id }}-form`). |
| `close_label` | Yes      | `aria-label` and tooltip for the ✕ button, and tooltip for the "Cancel" button. <br/> Describe what closing does, e.g. "Close without saving the grant." |

### Blocks

| Block                  | Required | Description                                                                                 |
| ---------------------- | :------: | ------------------------------------------------------------------------------------------- |
| `modal_title`          | Yes      | The heading text.                                                                           |
| `modal_body`           | Yes      | The modal's content.                                                                        |
| `modal_action_label`   | Yes      | Text of the action button.                                                                  |
| `modal_action_attrs`   | Yes      | Attributes on the action button, e.g. `type="submit" form="{{ modal_id }}-form"`. <br/> Replaces the default `type="button"`, so include a `type`. |
| `modal_subtitle`       | No       | Plain text under the title. The component places it inside a <br/> `<p class="header__subtitle">`, so don't add block elements <br/> like `<p>` or `<div>`. |
| `modal_modifier`       | No       | Modifier class on the `<dialog>`, e.g. <br/> `modal-dialog--create-grant`. Use it to set the width. |
| `modal_attrs`          | No       | Extra attributes on the `<dialog>`, e.g. `data-open-on-load`.                               |
| `modal_cancel_label`   | No       | Overrides the "Cancel" button's text. See [Button labels](#button-labels).                  |
| `modal_scripts`        | No       | Extra scripts. Keep `{{ block.super }}` so `modal-dialog.js` is still loaded.               |

### Opening the modal

| Situation                  | How                                                                    |
| -------------------------- | ---------------------------------------------------------------------- |
| From a button on the page  | Give the button `data-open-modal="<modal_id>"`.                        |
| Inserted by htmx           | Put `data-open-on-load` in `modal_attrs`. It opens as soon as it's inserted. |

### Forms

Put the `<form>` in `modal_body` with `id="{{ modal_id }}-form"`. The action button lives in the footer, outside the form, so connect it by setting `modal_action_attrs` to `type="submit" form="{{ modal_id }}-form"`.

If the submit fails, re-render the modal with the errors so the user stays in it. The grant modal's form does this by replacing its own container with the one from the response, so the `<dialog>` itself stays in place:

``` html
<form id="{{ modal_id }}-form"
      hx-post="{{ request.path }}"
      hx-target="closest .modal-dialog__container"
      hx-select=".modal-dialog__container"
      hx-swap="outerHTML">
```

### Width

By default, a modal is at most `24rem` wide. For a wider modal, add a modifier with a `max-width` to `.modal-dialog` in `_modal.scss`, and set it with the `modal_modifier` block:

``` scss
&--create-grant {
  max-width: 40rem;
}
```


## Behaviour

* **While open:** the rest of the page is inert, and focus stays inside the modal (native `showModal()`). The page behind the modal can't be scrolled.
* **Closing:** the modal closes on ✕, "Cancel", a click on the backdrop, or Esc.
* **Snackbars:** they are moved into the modal while it's open, so messages stay visible above it, and moved back when it closes.
* **Initial focus:** without `autofocus`, focus lands on the ✕ when the modal opens.
* **Footer layout:** automatic, so there's no need to set button widths in a new modal template.
    * In narrow modals (footer under `40rem`), the two buttons share the full width equally.
    * In wider modals, they are `12.5rem` each and sit in the bottom-right corner.

![The footer in a narrow and a wide modal](images/modal-dialog-footer-layouts.svg)


## Guidelines

### Footer

"Cancel" comes first and the action last, so the action is on the right. There's no universally agreed-upon UI/UX convention for the order of cancel/action pairs, so the important thing is to use the same order in every modal and other dialog with this pairing. This order also means keyboard users reach "Cancel" before the action, which matters for actions that can't be undone.

### Button labels

**"Cancel" button:** the default text is "cancel", which reads "Annullér" in Danish. It has its own translation context (`"modal dialog"`), so it is translated independently of other "cancel" buttons, such as stopping a scan.

For modals that only show information, where there's nothing to call off, override it with "close":

``` html
{% block modal_cancel_label %}
  {% trans "close"|capfirst %}
{% endblock %}
```

**Action button:** use the verb from the title, as a single word. The title already names the object. If the modal edits something that already exists, use "save" instead. Keep the same verb in the translations.

| Modal title              | Action button label          |
| ------------------------ | ---------------------------- |
| create grant             | create                       |
| release results to users | release                      |
| administer access        | save (edits existing access) |

### Accessibility

* Keep the HTML order the same as the visual order. Don't reorder buttons with CSS (e.g. `row-reverse`), or the Tab order won't match the screen.
* Put `autofocus` on the element the user should start with, e.g. the search field in the release-results modal.
* Don't open a modal from inside another modal.


## Files

| File                                                                  | Purpose                                     |
| --------------------------------------------------------------------- | ------------------------------------------- |
| `shared/templates/components/feedback/modals/modal-dialog.html`       | The component template.                     |
| `static/js/modals/modal-dialog.js`                                    | Opening, closing and snackbar handling.     |
| `static/scss/components/_modal.scss`                                  | Styling, footer layout and width modifiers. |
