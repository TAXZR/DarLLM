const paths = {
  plus: 'M12 5v14M5 12h14',
  send: 'M12 19V5M6 11l6-6 6 6',
  stop: 'M7 7h10v10H7z',
  menu: 'M4 7h16M4 12h16M4 17h10',
  back: 'M5 12h14M13 6l6 6-6 6',
  box: 'M12 3l8 4.500v9L12 21l-8-4.500v-9zM4 7.500l8 4.500 8-4.500M12 12v9',
  plug: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4',
  gear: 'M4 7h10M18 7h2M4 17h2M10 17h10M16 5v4M8 15v4',
  image: 'M4 5h16v14H4zM4 16l5-5 4 4 2-2 5 5M15.500 9.500h.01',
  tools: 'M4 20l9-9M14.5 4.5a4.500 4.500 0 0 0-1.500 6.500 4.500 4.500 0 0 0 6.500-1.500l-3 .5-2-2zM5 4l3 3M4 5l1-1 3 1v2H6zM14 14l5 5',
  save: 'M12 4v11M7 11l5 5 5-5M5 20h14',
  sound: 'M4 10v4h3l5 4V6L7 10zM15.500 9a4 4 0 0 1 0 6M18 6.500a8 8 0 0 1 0 11',
  bin: 'M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13M10.500 11v5M13.500 11v5',
  globe: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18',
  flag: 'M6 21V4M6 5h11l-2.500 4 2.500 4H6',
  copy: 'M9 9h11v11H9zM15 9V4H4v11h5',
  done: 'M5 13l4 4L19 7',
  before: 'M10 6l6 6-6 6',
  after: 'M14 6l-6 6 6 6',
  pen: 'M5 19l1-4L16.500 4.500a1.800 1.800 0 0 1 3 3L9 18zM14 7l3 3',
}

export function Icon({ name }: { name: keyof typeof paths }) {
  return (
    <svg className="i" viewBox="0 0 24 24" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  )
}
