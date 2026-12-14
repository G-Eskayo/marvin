// The dashboard's code style, checked only on the lines a PR adds (marvin#1679, rule_checks.py `style`).
// Measured 2026-12-10 over 490 dashboard JS/JSX files: single quotes (every import), no semicolons (22 of 30,106
// lines), double quotes in JSX attributes. A whole-file formatter matched only 54 of 490 files, so it would rewrite
// whole files on any touch and cause the conflicts this exists to prevent; these rules match what's already written.
export default [
  {
    files: ['**/*.js', '**/*.jsx', '**/*.mjs'],
    languageOptions: { ecmaVersion: 'latest', sourceType: 'module', parserOptions: { ecmaFeatures: { jsx: true } } },
    linterOptions: { reportUnusedDisableDirectives: 'off' },
    rules: {
      quotes: ['error', 'single', { avoidEscape: true, allowTemplateLiterals: true }],
      semi: ['error', 'never'],
      'jsx-quotes': ['error', 'prefer-double']
    }
  }
]
