// What the extensions of plugins add to the pages of SPADE. Each extension module can
// export `setup(spade)`, called with the functions below, and `Page`, its own page.
import { html } from "./lib.js";

export const registry = {
  events: [], // [prefix, describe(event) -> {icon, tone, text}]
  behaviourPanels: [], // [test(behaviour), Component({behaviour})]
  dashboardCards: [], // Component()
};

/** Describes the events whose kind starts with `prefix` (e.g. "bdi."). */
export function registerEventKind(prefix, describe) {
  registry.events.push([prefix, describe]);
}

/** Shows `Component` in the page of each behaviour for which `test(behaviour)` is true. */
export function registerBehaviourPanel(test, Component) {
  registry.behaviourPanels.push([test, Component]);
}

/** Shows `Component` in the dashboard. */
export function registerDashboardCard(Component) {
  registry.dashboardCards.push(Component);
}

export function describeExtensionEvent(event) {
  for (const [prefix, describe] of registry.events) {
    if (event.kind === prefix || event.kind.startsWith(prefix)) {
      try {
        const description = describe(event);
        if (description) return description;
      } catch (error) {
        console.error(`Cannot describe the event ${event.kind}`, error);
      }
    }
  }
  return null;
}

export function BehaviourPanels({ behaviour }) {
  return registry.behaviourPanels
    .filter(([test]) => {
      try {
        return test(behaviour);
      } catch {
        return false;
      }
    })
    .map(([, Component], i) => html`<${Component} key=${i} behaviour=${behaviour} />`);
}

export function DashboardCards() {
  return registry.dashboardCards.map((Component, i) => html`<${Component} key=${i} />`);
}

/** Imports the modules of the extensions (an extension that fails does not stop the page). */
export async function loadExtensions(extensions) {
  const modules = {};
  await Promise.all(
    (extensions || []).filter((e) => e.module).map(async (extension) => {
      try {
        const module = await import(extension.module);
        if (typeof module.setup === "function") {
          await module.setup({ extension, registerEventKind, registerBehaviourPanel, registerDashboardCard });
        }
        modules[extension.name] = module;
      } catch (error) {
        console.error(`Cannot load the extension ${extension.name}`, error);
      }
    }),
  );
  return modules;
}
