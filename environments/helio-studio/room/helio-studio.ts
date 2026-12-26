// Helio Studio: a drafting studio at dusk. Browser JavaScript, metres, +Y up, +Z toward the open front.
export function build({ kit, THREE }) {
  const decor = (position, size, color, extra = {}) =>
    kit.box({ position, size, color, collision: 'none', ...extra })

  // A repeatable scatter, so the room looks the same on every visit.
  let seed = 20261226
  const random = () => ((seed = (seed * 16807) % 2147483647) / 2147483647)

  const drawing = (width, height, paint) => {
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    paint(canvas.getContext('2d'), width, height)
    const texture = new THREE.CanvasTexture(canvas)
    texture.colorSpace = THREE.SRGBColorSpace
    texture.anisotropy = 8
    return texture
  }
  const sheet = (width, height, map, options = {}) => {
    const mesh = new THREE.Mesh(
      new THREE.PlaneGeometry(width, height),
      new THREE.MeshStandardMaterial({ map, roughness: 0.92, ...options }),
    )
    mesh.receiveShadow = true
    kit.root.add(mesh)
    kit.decor(mesh)
    return mesh
  }

  // The shell: ink-blue walls, walnut boards, the last light of the day.
  kit.room({
    floor: { width: 6, depth: 4, y: -0.75, color: '#7a5238' },
    walls: { height: 3, color: '#3b4a6b' },
    light: { color: '#ffd9b0', intensity: 1.15 },
  })
  decor([0, -0.75, -1.965], [6, 0.74, 0.05], '#26324d')
  decor([0, -0.01, -1.95], [6, 0.02, 0.06], '#c98f55')
  kit.rug({ position: [0.1, -0.75, 0.95], size: [3.1, 0.016, 1.4], color: '#5b4470', trim: '#e2a36b' })

  // The desk, and the robot's place on it.
  kit.counter({ id: 'desk', position: [0.1, -0.75, 0], size: [2.7, 0.75, 1.02], color: '#22314a', top: '#b0794c' })
  kit.lampSpot({ position: [-0.42, 0, -0.1], color: '#2c3e5c' })

  // A loose mug within reach. Helio's moves are planned to leave it standing.
  kit.cylinder({ id: 'mug', position: [-0.56, 0, -0.16], size: [0.082, 0.1, 0.082], mass: 0.15, color: '#d9694a' })

  // The rain window: dusk outside, drops running down the glass.
  kit.window({ id: 'window', position: [1.02, 0.12, -1.94], size: [1.75, 1.45, 0.09], panes: 3, seed: 26 })
  const dusk = sheet(
    1.7,
    1.4,
    drawing(256, 256, (c, w, h) => {
      const sky = c.createLinearGradient(0, 0, 0, h)
      sky.addColorStop(0, 'rgba(24, 24, 74, 0.86)')
      sky.addColorStop(0.55, 'rgba(98, 62, 128, 0.72)')
      sky.addColorStop(0.8, 'rgba(232, 128, 96, 0.55)')
      sky.addColorStop(1, 'rgba(32, 28, 66, 0.8)')
      c.fillStyle = sky
      c.fillRect(0, 0, w, h)
      for (let i = 0; i < 90; i++) {
        c.fillStyle = `rgba(255, 214, 140, ${0.35 + random() * 0.6})`
        c.fillRect(random() * w, h * (0.5 + random() * 0.46), 2, 2.6)
      }
    }),
    { transparent: true, emissive: '#8f7bd0', emissiveIntensity: 0.16 },
  )
  dusk.position.set(1.02, 0.845, -1.905)

  const DROPS = 110
  const rain = new Float32Array(DROPS * 6)
  const drops = Array.from({ length: DROPS }, () => ({
    x: 0.2 + random() * 1.64,
    y: random() * 1.36,
    long: 0.03 + random() * 0.08,
    speed: 0.25 + random() * 0.75,
  }))
  const rainShape = new THREE.BufferGeometry()
  rainShape.setAttribute('position', new THREE.BufferAttribute(rain, 3))
  const rainLines = new THREE.LineSegments(
    rainShape,
    new THREE.LineBasicMaterial({ color: '#cfdcff', transparent: true, opacity: 0.5 }),
  )
  rainLines.frustumCulled = false
  kit.root.add(rainLines)
  kit.decor(rainLines)
  const fall = (seconds) => {
    drops.forEach((drop, i) => {
      drop.y -= drop.speed * seconds
      if (drop.y < 0) drop.y += 1.36
      const top = Math.min(1.4, drop.y + drop.long)
      rain.set([drop.x, 0.155 + drop.y, -1.86, drop.x - 0.004, 0.155 + top, -1.86], i * 6)
    })
    rainShape.attributes.position.needsUpdate = true
  }
  fall(0)

  // The glowing monitor, with a strip that shows the live build.
  kit.monitor({ id: 'monitor', position: [0.72, 0, -0.22], size: [0.66, 0.46, 0.2], turn: -20, color: '#122039', text: 'studio-app', glow: 1.5 })
  kit.panel({ id: 'build', position: [0.99, 0, 0.12], size: [0.34, 0.1, 0.03], turn: -20, color: '#10192b', ink: '#8fe3d4', text: 'build idle', topic: 'ci/build' })
  kit.keyboard({ id: 'keyboard', position: [0.53, 0, 0.12], turn: -14 })

  // The sketchbook, open on a drawing of a lamp turning into a sun.
  kit.box({ id: 'sketchbook', position: [0.02, 0, 0.2], size: [0.44, 0.016, 0.3], turn: 9, color: '#20283c' })
  const page = sheet(
    0.42,
    0.28,
    drawing(840, 560, (c, w, h) => {
      c.fillStyle = '#f7eeda'
      c.fillRect(0, 0, w, h)
      c.fillStyle = 'rgba(90, 70, 60, 0.18)'
      c.fillRect(w / 2 - 5, 0, 10, h)
      c.lineCap = c.lineJoin = 'round'
      c.strokeStyle = '#33405e'
      c.lineWidth = 9
      c.beginPath()
      c.moveTo(90, 460)
      c.lineTo(250, 460)
      c.moveTo(170, 460)
      c.lineTo(130, 320)
      c.lineTo(230, 210)
      c.stroke()
      c.beginPath()
      c.moveTo(205, 180)
      c.lineTo(290, 170)
      c.lineTo(300, 270)
      c.closePath()
      c.stroke()
      c.strokeStyle = '#e07a4a'
      c.beginPath()
      c.arc(630, 280, 92, 0, Math.PI * 2)
      c.stroke()
      for (let i = 0; i < 16; i++) {
        const a = (i / 16) * Math.PI * 2
        const far = i % 2 ? 150 : 178
        c.beginPath()
        c.moveTo(630 + Math.cos(a) * 116, 280 + Math.sin(a) * 116)
        c.lineTo(630 + Math.cos(a) * far, 280 + Math.sin(a) * far)
        c.stroke()
      }
      c.fillStyle = '#33405e'
      c.font = 'italic 34px Georgia, serif'
      c.fillText('body, light, voice', 90, 525)
    }),
  )
  page.rotation.set(-Math.PI / 2, 0, THREE.MathUtils.degToRad(9))
  page.position.set(0.02, 0.0175, 0.2)
  decor([0.31, 0, 0.27], [0.012, 0.012, 0.17], '#e0a23c', { turn: 24 })
  decor([-0.8, 0, 0.3], [0.3, 0.004, 0.035], '#d8c48f', { turn: 12 })
  kit.cylinder({ id: 'pencils', position: [-0.98, 0, -0.02], size: [0.085, 0.11, 0.085], color: '#3f7f86' })
  for (const [dx, dz, color] of [[-0.015, 0.01, '#e0a23c'], [0.018, -0.008, '#d9694a'], [0.004, 0.02, '#8fe3d4']]) {
    decor([-0.98 + dx, 0.05, -0.02 + dz], [0.009, 0.13, 0.009], color)
  }

  // The pinboard: colour studies in Helio's own palette.
  kit.box({ id: 'pinboard', position: [-1.22, 0.3, -1.96], size: [1.36, 0.92, 0.035], color: '#9a6a43' })
  const studies = ['#ffb86b', '#7fd8e6', '#f29bb4', '#93d48a', '#8fa8f2', '#f5efe0']
  studies.forEach((ink, i) => {
    const study = sheet(
      0.33,
      0.33,
      drawing(256, 256, (c, w, h) => {
        c.fillStyle = '#f4ecdc'
        c.fillRect(0, 0, w, h)
        for (let ring = 5; ring > 0; ring--) {
          c.globalAlpha = 0.18 + 0.15 * (5 - ring)
          c.fillStyle = ink === '#f5efe0' ? '#b9b2a4' : ink
          c.beginPath()
          c.arc(w / 2, h / 2, ring * 20, 0, Math.PI * 2)
          c.fill()
        }
      }),
    )
    study.position.set(-1.63 + (i % 3) * 0.41, 0.97 - Math.floor(i / 3) * 0.41, -1.935)
    study.rotation.z = (random() - 0.5) * 0.14
  })

  kit.shelf({ id: 'shelf', position: [-2.4, -0.75, -1.78], size: [0.8, 1.6, 0.32], rows: 4, color: '#7d5233' })
  for (const [board, tint] of [[1, '#3f7f86'], [2, '#c8744a'], [3, '#54628c']]) {
    kit.row({ position: [-2.4, -0.75 + 0.0925 + (board * 1.48) / 3, -1.76], size: [0.66, 0.24, 0.18], color: tint, seed: board })
  }
  kit.plant({ id: 'plant', position: [1.72, -0.75, -1.66], size: [0.56, 1.32, 0.56], color: '#c8744a' })
  kit.pendant({ id: 'pendant', position: [-1.25, 1.2, -0.75], power: 3, color: '#c98f55' })

  return kit.finish({
    view: { back: 2.25, up: 0.2, overview: { x: -0.1, z: -0.25, azimuth: -0.1 } },
    update(_time, seconds) {
      if (Number.isFinite(seconds)) fall(Math.min(seconds, 0.1))
    },
  })
}
