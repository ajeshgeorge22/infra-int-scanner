import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, vi } from "vitest";

afterEach(() => { cleanup(); vi.restoreAllMocks(); });
// jsdom has no layout engine or modal dialogs.
window.scrollTo = () => undefined;
globalThis.ResizeObserver = class { observe() { return; } unobserve() { return; } disconnect() { return; } };
HTMLDialogElement.prototype.showModal = function () { this.open = true; };
