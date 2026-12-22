// Fails if www/panel.js uses syntax newer than ES5. Usage: npm install --no-save acorn && node tests/check_es5.js
var fs = require('fs'), path = require('path');
var file = path.join(__dirname, '..', 'www', 'panel.js');
require('acorn').parse(fs.readFileSync(file, 'utf8'), { ecmaVersion: 5 });
console.log('panel.js is ES5');
