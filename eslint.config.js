// Lint for the panel page's own scripts (CI only: the bot and the panel do not use Node).
import js from '@eslint/js';
import globals from 'globals';

export default [
  // The Ops dashboard is a build of another project.
  {ignores: ['src/wabot/panel_static/ops/']},
  {
    files: ['src/wabot/panel_static/**/*.js'],
    ...js.configs.recommended,
    languageOptions: {sourceType: 'module', globals: globals.browser},
  },
  {
    files: ['src/wabot/panel_static/sw.js'],
    languageOptions: {sourceType: 'script', globals: globals.serviceworker},
  },
];
