'use strict';
/* 点击绑定守卫（纯 Node）：bindBusyClick(selector, handler) 会把点击事件对象传给 handler。
 * 直接绑一个「第一个形参是数据」的函数，事件对象就会被当成那份数据——不报错、不进控制台，
 * 只有点那个按钮才看得见。2026-10 给「新建令牌」绑 createToken(fixedName) 就是这样坏的：
 * 命名框不弹，请求体成了 {"name":{}}，服务端 422（1.0.2x–1.0.39 都带着，2026-12 修）。
 * 钉住的不变量：全站 bindBusyClick 的裸函数绑定点，处理函数的声明不得带参数；
 * 需要传参就包一层箭头函数。 */

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { fe } = require('./_fixture.cjs');

const FRONTEND = path.resolve(__dirname, '..', '..', 'frontend');
const files = fs.readdirSync(FRONTEND).filter((f) => f.endsWith('.js'));
// 先去注释：注释里提到的旧写法（「别这样绑」）不是调用点
const strip = (code) => code.replace(/\/\*[\s\S]*?\*\//g, '').replace(/(^|[^:])\/\/.*$/gm, '$1');
const codes = files.map((f) => strip(fe(f)));

let bare = 0;
for (let i = 0; i < files.length; i++) {
  for (const m of codes[i].matchAll(/bindBusyClick\((['"])(#[\w-]+)\1,\s*([A-Za-z_$][\w$]*)\s*\)/g)) {
    bare++;
    const name = m[3];
    let params = null;
    for (const code of codes) {
      const d = code.match(new RegExp('(?:async\\s+)?function\\s+' + name + '\\s*\\(([^)]*)\\)'));
      if (d) { params = d[1].trim(); break; }
    }
    assert.notEqual(params, null, `${files[i]}：#${m[2].slice(1)} 绑的 ${name} 找不到函数定义`);
    assert.equal(params, '', `${files[i]}：#${m[2].slice(1)} 直接绑了带参数的 ${name}(${params})——` +
      'bindBusyClick 会把点击事件对象当成第一个实参，请包一层箭头函数');
  }
}
assert.ok(bare >= 10, 'bindBusyClick 的裸函数绑定点应有多处（守卫不是空跑）：' + bare);

console.log('CLICK_BINDING_OK');
