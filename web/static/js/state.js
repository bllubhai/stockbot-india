// What every page shares: the newest summary, and a way to say "something changed".

import { get } from "./api.js";

const bus = new EventTarget();
export const state = { home: null };

export const on = (name, act) => bus.addEventListener(name, (event) => act(event.detail));
export const tell = (name, detail) => bus.dispatchEvent(new CustomEvent(name, { detail }));

export async function loadHome() {
  state.home = await get("home");
  tell("home", state.home);
  return state.home;
}

/** Call after buying, selling, saving or planning, so counts and pages follow. */
export async function changed() {
  await loadHome();
  tell("changed");
}
