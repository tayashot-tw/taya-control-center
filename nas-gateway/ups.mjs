import net from 'node:net';

// Read-only NUT client. No credentials or control commands are sent.
export function readUps(host, port = 3493) {
  return new Promise((resolve, reject) => {
    let buffer = '';
    const socket = net.connect({host, port}, () => socket.write('LIST VAR ups\n'));
    const finish = (error, value) => { clearTimeout(deadline); socket.destroy(); error ? reject(error) : resolve(value); };
    const deadline = setTimeout(() => finish(Error('UPS timeout')), 4000);
    socket.on('error', error => finish(error));
    socket.on('end', () => { if (!buffer.includes('END LIST VAR ups')) finish(Error('UPS incomplete response')); });
    socket.on('data', chunk => {
      buffer += chunk.toString('utf8');
      if (buffer.length > 65536 || buffer.startsWith('ERR ')) return finish(Error('UPS invalid response'));
      if (!buffer.includes('END LIST VAR ups')) return;
      const vars = {};
      for (const line of buffer.split('\n')) {
        const match = /^VAR ups ([\w.]+) "([^"\r\n]*)"\r?$/.exec(line);
        if (match) vars[match[1]] = match[2];
      }
      finish(null, vars);
    });
  });
}

export function estimateElectricity(vars) {
  const number = key => vars[key] !== undefined && vars[key] !== '' && Number.isFinite(Number(vars[key])) ? Number(vars[key]) : null;
  const load = number('ups.load'), rated = number('ups.realpower.nominal'), measured = number('ups.realpower');
  const watts = measured !== null && measured >= 0 ? measured : load !== null && load >= 0 && load <= 100 && rated > 0 ? rated * load / 100 : null;
  const perKwh = 2;
  const projection = hours => watts === null ? null : {kwh: watts / 1000 * hours, cost: watts / 1000 * hours * perKwh};
  return {observedAt: new Date().toISOString(), model: vars['ups.model'] || 'UPS', status: vars['ups.status'] || '', watts, estimated: measured === null || measured < 0, loadPercent: load, batteryPercent: number('battery.charge'), runtimeSeconds: number('battery.runtime'), rate: perKwh, currency: 'TWD', day: projection(24), month30: projection(720)};
}

export function createUpsStatus(host) {
  let cached, expires = 0, pending;
  return async () => {
    if (cached && Date.now() < expires) return cached;
    if (!pending) pending = readUps(host).then(vars => { cached = estimateElectricity(vars); expires = Date.now() + 15000; return cached; }).finally(() => { pending = null; });
    return pending;
  };
}
