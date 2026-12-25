// Exercise upstream's profile contract in a scratch directory, never a real profile.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { registerHooks } from 'node:module';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

// Upstream's bundler resolves extensionless TypeScript imports; Node does not.
registerHooks({
  resolve(specifier, context, next) {
    try {
      return next(specifier, context);
    } catch (error) {
      if (error.code !== 'ERR_MODULE_NOT_FOUND' || !/^\.{1,2}\//.test(specifier) || path.extname(specifier)) throw error;
      return next(specifier + '.ts', context);
    }
  }
});

const source = path.resolve(process.argv[2]);
const load = file => import(pathToFileURL(path.join(source, 'apps/desktop/electron', file)));
const { applyDesktopIdentity, PRODUCT_IDENTITY } = await load('product-identity.ts');
assert.equal(PRODUCT_IDENTITY.light, true);

const appData = fs.mkdtempSync(path.join(os.tmpdir(), 'hermes-profile-'));
try {
  const shared = path.join(appData, 'Hermes');
  const light = path.join(appData, 'HermesLight');
  fs.mkdirSync(shared);
  fs.writeFileSync(path.join(shared, 'marker'), 'full-desktop');
  const launch = env => {
    const selected = { paths: [], names: [] };
    const displayName = applyDesktopIdentity({
      getPath: name => (assert.equal(name, 'appData'), appData),
      setPath: (name, value) => (assert.equal(name, 'userData'), selected.paths.push(value)),
      setName: value => selected.names.push(value)
    }, PRODUCT_IDENTITY, env);
    assert.equal(displayName, 'Hermes Light');
    assert.deepEqual(selected.names, ['Hermes Light']);
    return selected.paths;
  };
  // Light keeps one stable folder across launches and leaves full Desktop's alone.
  assert.deepEqual(launch({}), [light]);
  fs.writeFileSync(path.join(light, 'marker'), 'preserved-settings');
  assert.deepEqual(launch({}), [light]);
  assert.equal(fs.readFileSync(path.join(light, 'marker'), 'utf8'), 'preserved-settings');
  assert.deepEqual(fs.readdirSync(shared), ['marker']);
  assert.equal(fs.readFileSync(path.join(shared, 'marker'), 'utf8'), 'full-desktop');
  const custom = path.join(appData, 'custom');
  assert.deepEqual(launch({ HERMES_DESKTOP_USER_DATA_DIR: custom }), [custom]);
} finally {
  fs.rmSync(appData, { recursive: true, force: true });
}
console.log('Stable Light profile contract passed (synthetic profile, no user data accessed).');
