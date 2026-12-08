// Build tools do not check unbound variables in JSX; fail CI on runtime ReferenceErrors.
export default [{
  files: ['**/*.{js,jsx}'],
  languageOptions: {
    ecmaVersion: 'latest', sourceType: 'module',
    parserOptions: {ecmaFeatures: {jsx: true}},
    globals: Object.fromEntries([
      'window','document','location','history','fetch','URL','URLSearchParams',
      'AbortController','Event','setInterval','clearInterval','setTimeout','clearTimeout',
      'console','navigator','localStorage','sessionStorage','performance','crypto'
    ].map(name=>[name,'readonly']))
  },
  rules: {'no-undef':'error'}
}];
