# Popovers

## Overview

The popover shows additional information, like error messages or tips, in a floating box when the user hovers over a trigger element (usually an icon). Use it for status messages or extra context about an element on the page.

!!! Note
    Don't use it for information the user must see or act on. A popover is only visible while hovering, so it's easy to miss.


## Example

Set `popover_data` in the view:

``` python
context["popover_data"] = {
    "status": _("No action required:"),
    "title": _("A temporary error occurred during the latest check of this result. "
               "OSdatascanner will automatically check this result again as part of the next scan."),
    "subtitle": "",
}
```

Add the trigger and the popover to the template:

``` html
<i class="material-symbols popoverTrigger popover__trigger-element"
   data-popover-id="popover-example">info</i>

<div id="popover-example" class="popover popover--yellow">
  {% include "components/modals/popover_component.html" with popover_data=popover_data %}
</div>
```


## Reference

### Context variables

| Variable                | Required | Description                                                                |
| ----------------------- | :------: | -------------------------------------------------------------------------- |
| `popover_data.status`   | Yes      | Short status line shown first, e.g. "No action required:".                 |
| `popover_data.title`    | Yes      | The main message.                                                          |
| `popover_data.subtitle` | No       | Additional details.                                                        |
| `error_text`            | No       | Technical error text, shown in its own section below the <br/> message.    |

You can add more keys to `popover_data` if you extend the template.

### Trigger element

| Attribute / class            | Description                                                          |
| ---------------------------- | -------------------------------------------------------------------- |
| `popoverTrigger`             | Required. The JavaScript attaches the hover listeners to this class. |
| `popover__trigger-element`   | Styling for the trigger.                                             |
| `data-popover-id`            | The `id` of the popover container to show.                           |

### Modifiers

Add a theme to the popover container with a BEM modifier, `popover--<modifier>`. At the moment, the only available modifier is `popover--yellow`.


## Behaviour

* The popover is hidden by default.
* It's shown while the mouse is over the trigger element, and hidden again when the mouse leaves.
* Listeners are attached on page load and after every htmx swap, so triggers inserted by htmx work too.


## Guidelines

* Keep the content concise and informative.
* Use it for supplementary information that doesn't require immediate action, so the page's main content stays clear.
* Mark all text for translation with `gettext` (`_("...")`).
* Test the popover for accessibility, and make sure it's readable and reachable with the keyboard.


## Files

| File                                                | Purpose                      |
| --------------------------------------------------- | ---------------------------- |
| `report/*/components/modals/popover_component.html` | The component template.      |
| `static/js/modals/popover.js`                       | Shows and hides the popover. |
| `static/scss/components/_popover.scss`              | Styling and modifiers.       |
