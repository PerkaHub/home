import globals from "globals";

export default [
  {
    ignores: [
      "dist/**",
      "playwright-report/**",
      "test-results/**",
      "src/schemas.generated.js",
    ],
  },
  {
    files: ["**/*.{js,mjs}"],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
    rules: { "no-unused-vars": "error", "no-undef": "error", eqeqeq: "error" },
  },
];
