    function drawMotif(kind, brush, random, particle, surface) {
      if (kind !== 'accept') return drawPoster(kind, brush, random, particle);
      const ink = '#135eab', ice = '#affff5', light = '#f2ffff';
      const horizon = position => 400 + Math.abs(position - 406) * .32;
      surface(horizon, [[0, '#fff'], [.19, '#edfaff'], [.32, '#93edeb'], [.44, '#1b94c8'],
                        [.6, '#1552a1'], [.83, '#0a2e61'], [1, '#06162f']]);

      function strands(count, path, tone, opacity, steps = 360) {
        for (let row = 0; row < count; row++) {
          const depth = row / (count - 1);
          const color = tone(depth);
          brush.beginPath();
          for (let index = 0; index <= steps; index++) {
            brush.lineTo(...path(index / steps, depth));
          }
          brush.lineWidth = row % 9 ? .65 : 1.35;
          brush.strokeStyle = color;
          brush.globalAlpha = opacity * (row % 9 ? .56 : 1);
          brush.stroke();
          brush.fillStyle = color;
          for (let index = 0; index < 90; index++) {
            const [left, top] = path(random(), depth);
            brush.globalAlpha = random() * .8;
            particle(left, top, .3 + random() ** 3 * 1.15);
          }
        }
      }

      function dust(count, path) {
        for (let index = 0; index < count; index++) {
          const [left, top] = path(random(), random());
          const height = top + (random() + random() - 1) * 112;
          brush.globalAlpha = .1 + random() * .55;
          brush.fillStyle = height < horizon(left) - 15 ? '#258eca' : light;
          particle(left, height, .22 + random() ** 4 * 1.18);
        }
      }

      if (kind === 'accept') {
        const project = (column, row, layer) => [400 + (column - row) * 290, 183 + (column + row) * 121 + layer * 87];
        dust(8000, (column, row) => project(column, row, random() * 3));
        for (let layer = 3; layer >= 0; layer--) {
          const tint = layer > 1 ? ice : ink;
          brush.globalAlpha = .78;
          const wash = brush.createLinearGradient(0, 155 + layer * 87, 0, 420 + layer * 87);
          wash.addColorStop(0, layer ? '#0875ac' : '#fbffff');
          wash.addColorStop(.72, layer ? '#154a94' : '#87ebed');
          wash.addColorStop(1, layer ? '#163e85' : '#2194c7');
          brush.fillStyle = wash;
          brush.beginPath();
          for (const [column, row] of [[0,0],[1,0],[1,1],[0,1]]) brush.lineTo(...project(column, row, layer));
          brush.closePath();
          brush.fill();
          brush.strokeStyle = tint;
          brush.lineWidth = 1.5;
          brush.stroke();
          for (const flip of [false, true]) {
            strands(19, (along, across) => flip ? project(across, along, layer) : project(along, across, layer), () => tint, .52, 12);
          }
          brush.globalAlpha = .95;
          for (const column of [0, .5, 1]) for (const row of [0, .5, 1]) {
            const [left, top] = project(column, row, layer);
            brush.fillStyle = tint;
            particle(left, top, 4.5);
            brush.fillStyle = light;
            particle(left, top, 2.4);
          }
        }
      }
      brush.globalAlpha = 1;
    }

    function drawPoster(kind, brush, random, particle) {
      const navy = '#06162f', frost = '#b5fff4', cobalt = '#114799';
      const turn = 2 * Math.PI;
      function ramp(gradient, stops) {
        for (const [position, color] of stops) gradient.addColorStop(position, color);
        return gradient;
      }
      function band(top, bottom, stops) {
        return ramp(brush.createLinearGradient(0, top, 0, bottom), stops);
      }
      function trace(path, color, weight, opacity = 1) {
        brush.strokeStyle = color;
        brush.lineWidth = weight;
        brush.globalAlpha = opacity;
        brush.stroke(path);
        brush.globalAlpha = 1;
      }
      function fill(path, paint) {
        brush.fillStyle = paint;
        brush.fill(path);
      }
      function field(paint) {
        brush.fillStyle = paint;
        brush.fillRect(0, 0, 800, 840);
      }
      function spray(count, sample) {
        for (let index = 0; index < count; index++) {
          const [left, top, color, radius] = sample(random(), random());
          if (left < 0 || left > 800 || top < 108 || top > 670) continue;
          brush.globalAlpha = .12 + .75 * random();
          brush.fillStyle = color;
          particle(left, top, radius || .23 + random() ** 5 * 1.15);
        }
        brush.globalAlpha = 1;
      }
      function ring(left, top, radius, aspect = 1, tilt = 0) {
        const path = new Path2D();
        path.ellipse(left, top, radius, radius * aspect, tilt, 0, turn);
        return path;
      }
      brush.save();
      field(band(200, 670, [[0,'white'],[.42,'#ecfaff'],[.7,'#157fc0'],[1,navy]]));
      if (kind === 'capacity') {
        field(band(200,610,[[0,'white'],[.43,'#d8faff'],[.69,'#45c4dc'],[1,navy]]));
        for (let level = 9; level >= 0; level--) {
          const corner = 24 + 92 * level;
          const height = 595 - 25 * level - 2.05 * level ** 2;
          const span = 252 - 6 * level;
          brush.save();
          brush.translate(corner, height);
          const wall = new Path2D(`M0 0 L${-span} ${-span*.45} V520 H0 Z`);
          const edge = new Path2D('M0 0 L33 -15 V520 H0 Z');
          const rim = new Path2D(`M0 0 l33 -15 l${-span} ${-span*.45} l-33 15 Z`);
          const glass = ramp(brush.createLinearGradient(-span,-span*.45,0,45), [
            [0,'#77f4eb'],[.28,'#20b9db'],[.58,'#0e72bccc'],[.89,'#103d88ed'],[1,'#072251']]);
          fill(wall, glass);
          fill(edge, ramp(brush.createLinearGradient(0,0,33,0), [
            [0,'#5ef2ef'],[.18,'#1683bd'],[.88,'#092452'],[1,'#5dc1e1']]));
          fill(rim, ramp(brush.createLinearGradient(-span,0,33,0), [
            [0,'#1788bc'],[.28,'#79f5ea'],[.67,'#e1ffff'],[1,'#44cde6']]));
          trace(rim, 'white', 1.6);
          trace(edge, frost, 1.1, .88);
          for (let offset = 4; offset < span; offset += 4) {
            const start = -offset*.45;
            trace(new Path2D(`M${-offset} ${start} v460`), frost, .68, .08 + .36*random()**3);
          }
          brush.restore();
          spray(1700, (along, depth) => {
            const offset = along * span;
            return [corner-offset, height-offset*.45+depth**3*148, frost];
          });
        }
      } else if (kind === 'stress') {
        field(band(215,630,[[0,'white'],[.4,'#ddfaff'],[.65,'#6dece8'],[.89,cobalt],[1,navy]]));
        const peaks = [[-98,298],[58,268],[217,350],[362,215],[489,285],[672,153],[772,248],[872,195]];
        for (const [left, top] of peaks) {
          const face = new Path2D();
          face.moveTo(left-535,725);
          face.lineTo(left,top);
          face.lineTo(left+95,725);
          const shade = brush.createLinearGradient(left-285, top+230, left+36, top+255);
          fill(face,ramp(shade,[[0,'#56deea'],[.34,'#147dc1'],[.77,'#08327a'],[1,navy]]));
          const edge = new Path2D();
          edge.moveTo(left,top);
          edge.lineTo(left+95,725);
          edge.lineTo(left+247,725);
          fill(edge,band(top,704,[[0,'#9effef'],[.38,'#1098bf'],[.82,'#0a407b'],[1,navy]]));
          for (let ray = 0; ray < 88; ray++) {
            const path = new Path2D();
            path.moveTo(left,top);
            path.lineTo(left-535+ray*7.1,725);
            trace(path, frost, .55, ray % 7 ? .18 : .6);
          }
          spray(3200, (along, spread) => [left - along*535 + (spread-.5)*76, top+(725-top)*along,
                                         spread < .5 ? cobalt : frost]);
          for (let beam = 1; beam <= 11; beam++) {
            const path = new Path2D();
            path.moveTo(left-4*beam,top+beam*1.2);
            path.lineTo(left-535-10*beam,725);
            trace(path, '#144691', .6, .55 - beam*.04);
          }
        }
      } else if (kind === 'soak') {
        const center = [286, 966];
        const radius = 662;
        field(ramp(brush.createRadialGradient(...center, 0, ...center, 813), [
          [0,navy],[.58,navy],[.71,'#144292'],[.79,'#1aaacc'],[.812,frost],
          [.818,'#ffffff'],[.823,'#94efe6'],[.86,'#d9f9ff'],[1,'white']]));
        for (let line = 0; line < 95; line++) {
          trace(ring(...center, radius - (line/95)**1.5*240), frost, line%9 ? .5 : 1.2, .38);
        }
        for (let line = 1; line <= 17; line++) {
          trace(ring(...center, radius + 7*line), '#147eac', .75, .44-line*.019);
        }
        spray(34000, (along, depth) => {
          const angle = 4 + along*1.98;
          const distance = radius + 105 - depth*367;
          return [center[0]+distance*Math.cos(angle), center[1]+distance*Math.sin(angle), distance > radius ? '#2686bb' : frost];
        });
        for (let line = 0; line < 23; line++) {
          trace(ring(384, 390, 535, .133+line*.0015, -.39), line%5 ? '#1060a0' : '#ffffff', .95,.63);
        }
        const moon = ring(623, 207, 40);
        fill(moon, ramp(brush.createRadialGradient(604,178,1,627,216,47),
          [[0,'#dbffff'],[.28,'#5be7e1'],[.64,'#166db4'],[1,navy]]));
        trace(ring(623,207,48), '#288cb5', .8, .72);
      } else if (kind === 'replay') {
        field(band(208,638,[[0,'white'],[.26,'#d3faff'],[.49,'#298ec4'],[.73,'#0a3875'],[1,navy]]));
        const axis = left => 510 - left*.29;
        const gates = [[710,77],[656,92],[589,111],[505,137],[399,175],[259,232]];
        const metal = band(170,621,[[0,'#0a366f'],[.3,'#168bbd'],[.57,'#51ebe5'],[.86,'#bffff5'],[1,'#136a9f']]);
        function drawGates(front) {
          for (const [left, radius] of gates) {
            const start = front ? -.5*Math.PI : .5*Math.PI;
            const arc = (size, from, to) => {
              const path = new Path2D();
              path.ellipse(left, axis(left), size*.62, size, .31, from, to);
              return path;
            };
            for (const offset of [-12,-5,0,4,18]) {
              trace(arc(radius+offset,start,start+Math.PI),metal,offset === 0 ? radius*.025 : .9);
            }
            for (let tick = 0; tick < 144; tick++) {
              const angle = start + tick*Math.PI/144;
              const length = tick%12 === 0 ? 20 : 6;
              trace(arc(radius+length/2+6,angle,angle+.004),metal,length, .88);
            }
          }
        }
        drawGates(false);
        const beam = band(266,606,[[0,cobalt],[.22,'#0785be'],[.43,'#93fff3'],[.63,'#0faccd'],[1,'#073272']]);
        for (let lane = 0; lane < 510; lane++) {
          const depth = random()*2-1;
          const track = left => axis(left) + depth*(20+147*(1-left/880)**2);
          const path = new Path2D();
          for (let left = -10; left <= 820; left += 10) path.lineTo(left,track(left));
          trace(path,beam,.5+random()*1.6,.27);
          const tint = lane%5 === 0 ? navy : frost;
          const start = random()*245-160;
          const length = 7+random()**3*95;
          for (let left = start; left < 820; left += 264-left*.18) {
            const end = left+length*(1-left/1020);
            trace(new Path2D(`M${left} ${track(left)} L${end} ${track(end)}`),tint,.5+random()**6*3,.83);
          }
        }
        spray(13500, (along, depth) => [along*800,axis(along*800)+(depth-.5)*(467-381*along),random()<.2 ? cobalt : frost]);
        drawGates(true);
      }
      const grain = brush.createImageData(800, 640);
      for (let index = 0; index < grain.data.length; index += 4) {
        const shade = random() > .5 ? 255 : 0;
        grain.data[index] = grain.data[index+1] = grain.data[index+2] = shade;
        grain.data[index+3] = 31 * random();
      }
      const paper = document.createElement('canvas');
      paper.width = 800;
      paper.height = 640;
      paper.getContext('2d').putImageData(grain, 0, 0);
      brush.globalCompositeOperation = 'overlay';
      brush.drawImage(paper, 0, 55);
      brush.restore();
      field(band(112,148,[[0,'white'],[1,'#ffffff00']]));
    }
