const integer = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });
const oneDecimal = new Intl.NumberFormat("en-GB", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});
const percent = new Intl.NumberFormat("en-GB", {
  style: "percent",
  maximumFractionDigits: 1,
});
const dayFormat = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
});
const dateTimeFormat = new Intl.DateTimeFormat("en-GB", {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

export const formatInteger = (value: number | null | undefined): string =>
  value == null || Number.isNaN(value) ? "–" : integer.format(value);

export const formatDecimal = (value: number | null | undefined): string =>
  value == null || Number.isNaN(value) ? "–" : oneDecimal.format(value);

export const formatShare = (value: number | null | undefined): string =>
  value == null || Number.isNaN(value) ? "–" : percent.format(value);

/** Accept an ISO string (JSON values) or epoch milliseconds (Arrow timestamps). */
export const toDate = (
  value: string | number | Date | null | undefined,
): Date | null => {
  if (value == null) return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
};

export const formatDay = (
  value: string | number | Date | null | undefined,
): string => {
  const date = toDate(value);
  return date === null ? "–" : dayFormat.format(date);
};

export const formatDateTime = (
  value: string | number | Date | null | undefined,
): string => {
  const date = toDate(value);
  return date === null ? "–" : dateTimeFormat.format(date);
};

export const formatYear = (
  value: string | number | Date | null | undefined,
): string => {
  const date = toDate(value);
  return date === null ? "–" : String(date.getFullYear());
};

/** Resolve a page token at render time so Plot output follows the active theme. */
export const cssToken = (name: string, fallback: string): string => {
  const value = getComputedStyle(document.documentElement).getPropertyValue(
    name,
  );
  return value.trim() === "" ? fallback : value.trim();
};
