// @ts-check
const eslint = require('@eslint/js');
const { defineConfig } = require('eslint/config');
const tseslint = require('typescript-eslint');
const angular = require('angular-eslint');

const htmlSink =
  'Render text with interpolation only; HTML from the API or the model is never trusted.';

module.exports = defineConfig([
  {
    files: ['**/*.ts'],
    extends: [
      eslint.configs.recommended,
      tseslint.configs.recommended,
      tseslint.configs.stylistic,
      angular.configs.tsRecommended,
    ],
    processor: angular.processInlineTemplates,
    rules: {
      '@angular-eslint/directive-selector': [
        'error',
        {
          type: 'attribute',
          prefix: 'app',
          style: 'camelCase',
        },
      ],
      '@angular-eslint/component-selector': [
        'error',
        {
          type: 'element',
          prefix: 'app',
          style: 'kebab-case',
        },
      ],
      // Security: no dynamic code, no HTML sinks, no sanitizer bypasses (SPEC.md sections 12 and 15).
      'no-eval': 'error',
      'no-implied-eval': 'error',
      'no-new-func': 'error',
      'no-script-url': 'error',
      'no-restricted-properties': [
        'error',
        { property: 'innerHTML', message: htmlSink },
        { property: 'outerHTML', message: htmlSink },
        { property: 'insertAdjacentHTML', message: htmlSink },
        { object: 'document', property: 'write', message: htmlSink },
        { property: 'bypassSecurityTrustHtml', message: htmlSink },
        { property: 'bypassSecurityTrustScript', message: htmlSink },
        { property: 'bypassSecurityTrustStyle', message: htmlSink },
        { property: 'bypassSecurityTrustUrl', message: htmlSink },
        { property: 'bypassSecurityTrustResourceUrl', message: htmlSink },
      ],
      '@typescript-eslint/no-explicit-any': 'error',
    },
  },
  {
    files: ['**/*.html'],
    extends: [angular.configs.templateRecommended, angular.configs.templateAccessibility],
    rules: {
      // The production CSP allows no inline styles: use classes; [style.x] bindings are applied through the CSSOM.
      '@angular-eslint/template/no-inline-styles': [
        'error',
        { allowNgStyle: false, allowBindToStyle: true },
      ],
    },
  },
]);
