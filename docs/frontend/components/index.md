# Components

Reusable template components for the Admin and Report applications. Each component has its own page with an example, a reference and guidelines.


## Documented components

| Component                        | Category | Use it for                                                    |
| -------------------------------- | -------- | ------------------------------------------------------------- |
| [Modal dialogs](modal-dialog.md) | Feedback | Dialogs that need the user's attention or a decision.         |
| [Popovers](popover.md)           | Utility  | Extra information shown in a floating box on hover.           |


## Where components live

* Components used by both Admin and Report live in `shared/templates/components/<category>/`.
* Components used by only one application stay in that application's own `templates/components/` folder, even when they extend a shared component. For example, the shared `modal-dialog.html` lives in `shared`, but the release-results modal that extends it lives in the Report application.


## Categories

Use this table to decide which category folder a new component belongs in. It matches the categories in `shared/templates/README.md`.

| Category       | Description                                                   | Examples                                                                              |
| -------------- | ------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| **Navigation** | Navigating within the application.                            | menus, breadcrumbs, tabs, pagination, sidebars                                        |
| **Input**      | Lets users enter data.                                        | text fields, checkboxes, radio buttons, dropdowns, toggles, date pickers, file upload |
| **Display**    | Displays content and information to the user.                 | cards, lists, tables, accordions, image carousels                                     |
| **Feedback**   | Gives the user feedback in response to their actions.         | alerts, toasts, progress bars, modals, snackbars                                      |
| **Containers** | Manages the layout or state of the components they contain.   | tabs, accordions, panels                                                              |
| **Utility**    | Gives the user additional information or options, concisely.  | toolbars, tooltips, popovers, helper text                                             |
| **Decorative** | Primarily used for aesthetic enhancement.                     | icons, dividers, decorative banners                                                   |


## Documenting a new component

Add a page in this folder and link it in the table above and in `mkdocs.yml`. Use the same sections as the existing pages:

1. **Overview** – what the component is for, and when not to use it.
2. **Anatomy** – a figure of the component's parts, with a table of what each part is and where it comes from.
3. **Example** – a minimal, complete example to copy.
4. **Reference** – context variables, blocks or parameters.
5. **Behaviour** – what happens automatically.
6. **Guidelines** – labels, accessibility and best practices.
7. **Files** – paths to the template, JavaScript and SCSS.
