/** @type {import('tailwindcss').Config} */
module.exports = {
  content: ["./templates/**/*.html", "./apps/**/templates/**/*.html", "./static/js/**/*.js", "./apps/**/*.py"],
  // Classes built from model values in templates, e.g. "badge-{{ incident.status }}".
  safelist: [{ pattern: /^(cat|badge|prio)-/ }],
  theme: {
    extend: {
      colors: {
        navy: { DEFAULT: "#0F172A", 800: "#1E293B", 700: "#334155" },
        brand: { DEFAULT: "#2563EB", 50: "#EFF6FF", 100: "#DBEAFE", 700: "#1D4ED8" },
        safe: { DEFAULT: "#16A34A", 50: "#F0FDF4", 100: "#DCFCE7", 700: "#15803D" },
        alert: { DEFAULT: "#DC2626", 50: "#FEF2F2", 100: "#FEE2E2", 700: "#B91C1C" },
        warn: { DEFAULT: "#F59E0B", 50: "#FFFBEB", 100: "#FEF3C7", 700: "#B45309" },
        canvas: "#F8FAFC",
      },
      fontFamily: {
        sans: ['"Golos Text"', "system-ui", "-apple-system", "Segoe UI", "Roboto", "sans-serif"],
      },
      fontSize: {
        xs: ["0.75rem", { lineHeight: "1rem" }],
        sm: ["0.8125rem", { lineHeight: "1.25rem" }],
        base: ["0.9375rem", { lineHeight: "1.5rem" }],
        lg: ["1.125rem", { lineHeight: "1.625rem" }],
        xl: ["1.375rem", { lineHeight: "1.875rem" }],
        "2xl": ["1.75rem", { lineHeight: "2.125rem" }],
      },
      borderRadius: { DEFAULT: "6px", md: "6px", lg: "8px", xl: "10px" },
    },
  },
  plugins: [],
};
