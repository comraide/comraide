import '@testing-library/jest-dom/vitest';

// jsdom does not implement scrollIntoView; the messenger relies on it for
// initial positioning only, so a no-op stub is sufficient in tests.
if (!Element.prototype.scrollIntoView) {
  Element.prototype.scrollIntoView = () => undefined;
}
