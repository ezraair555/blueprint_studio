/* Blueprint Studio — core: utilities, icons, model, state, history, API */
(function () {
  'use strict';
  const BP = (window.BP = window.BP || {});

  // ---------------------------------------------------------------- icons
  const P = {
    'pointer': '<path d="M4 3l7.5 18 2.4-7.6L21.5 11z"/>',
    'hand': '<path d="M18 11V6a2 2 0 0 0-4 0v5"/><path d="M14 10V4a2 2 0 0 0-4 0v6"/><path d="M10 10.5V6a2 2 0 0 0-4 0v8"/><path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.9-6-2.4l-3.6-3.6a2 2 0 0 1 2.8-2.8L7 15"/>',
    'frame': '<path d="M22 6H2M22 18H2M6 2v20M18 2v20"/>',
    'square': '<rect x="4" y="4" width="16" height="16" rx="2"/>',
    'circle': '<circle cx="12" cy="12" r="8.5"/>',
    'line': '<path d="M5 19L19 5"/>',
    'arrow': '<path d="M5 19L19 5M9 5h10v10"/>',
    'type': '<path d="M5 6V4h14v2M12 4v16M9 20h6"/>',
    'image': '<rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="M21 15l-3.1-3.1a2 2 0 0 0-2.8 0L6 21"/>',
    'kpi': '<path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 5-6"/>',
    'chart': '<path d="M3 3v18h18"/><rect x="7" y="11" width="3" height="6"/><rect x="12" y="7" width="3" height="10"/><rect x="17" y="13" width="3" height="4"/>',
    'table': '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M9 3v18"/>',
    'note': '<path d="M15.5 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V8.5z"/><path d="M15 3v6h6"/>',
    'undo': '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-15-6.7L3 13"/>',
    'redo': '<path d="M21 7v6h-6"/><path d="M3 17a9 9 0 0 1 15-6.7L21 13"/>',
    'plus': '<path d="M12 5v14M5 12h14"/>',
    'minus': '<path d="M5 12h14"/>',
    'x': '<path d="M18 6L6 18M6 6l12 12"/>',
    'check': '<path d="M20 6L9 17l-5-5"/>',
    'chevron-down': '<path d="M6 9l6 6 6-6"/>',
    'chevron-right': '<path d="M9 6l6 6-6 6"/>',
    'eye': '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    'eye-off': '<path d="M9.9 4.2A10 10 0 0 1 12 4c6.5 0 10 8 10 8a17 17 0 0 1-2.2 3.2M6.6 6.6A17 17 0 0 0 2 12s3.5 8 10 8a9.7 9.7 0 0 0 5.4-1.6"/><path d="M2 2l20 20"/><path d="M14.1 14.1a3 3 0 1 1-4.2-4.2"/>',
    'lock': '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
    'unlock': '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 7.9-1"/>',
    'trash': '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6"/>',
    'pencil': '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    'copy': '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1"/>',
    'download': '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
    'upload': '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
    'play': '<path d="M6 4l14 8-14 8z"/>',
    'refresh': '<path d="M21 12a9 9 0 0 1-15.5 6.2L3 16M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M3 21v-5h5"/>',
    'palette': '<circle cx="13.5" cy="6.5" r="1"/><circle cx="17.5" cy="10.5" r="1"/><circle cx="8.5" cy="7.5" r="1"/><circle cx="6.5" cy="12.5" r="1"/><path d="M12 2a10 10 0 0 0 0 20c1.1 0 2-.9 2-2 0-.5-.2-1-.5-1.3-.3-.4-.5-.8-.5-1.3 0-1.1.9-2 2-2h2.3A5.6 5.6 0 0 0 22 9.8C22 5.5 17.5 2 12 2z"/>',
    'git-branch': '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><circle cx="6" cy="18" r="2.5"/><path d="M6 8.5v7M18 15.5V12a4 4 0 0 0-4-4H8.5"/>',
    'file-code': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M10 13l-2 2 2 2M14 13l2 2-2 2"/>',
    'layers-3': '<path d="M12 2l10 5-10 5L2 7z"/><path d="M2 12l10 5 10-5"/><path d="M2 17l10 5 10-5"/>',
    'sun-moon': '<path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9z"/>',
    'keyboard': '<rect x="2" y="6" width="20" height="12" rx="2"/><path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M7 14h10"/>',
    'sparkles': '<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/><path d="M19 3v4M21 5h-4M5 17v4M7 19H3"/>',
    'database': '<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14c0 1.7 4 3 9 3s9-1.3 9-3V5"/><path d="M3 12c0 1.7 4 3 9 3s9-1.3 9-3"/>',
    'filter': '<path d="M22 3H2l8 9.5V19l4 2v-8.5z"/>',
    'columns': '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M12 3v18"/>',
    'merge': '<path d="M8 6l4-4 4 4M12 2v10.3a4 4 0 0 1-1.2 2.9L4 22M20 22l-5-5"/>',
    'sigma': '<path d="M18 7V4H6l6 8-6 8h12v-3"/>',
    'copy-x': '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M4 16V4h12M12.5 12.5l4 4M16.5 12.5l-4 4"/>',
    'code': '<path d="M16 18l6-6-6-6M8 6l-6 6 6 6"/>',
    'shield': '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/><path d="M9 12l2 2 4-4"/>',
    'save': '<path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><path d="M17 21v-8H7v8M7 3v5h8"/>',
    'globe': '<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15 15 0 0 1 0 20M12 2a15 15 0 0 0 0 20"/>',
    'link': '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
    'component': '<path d="M12 2l4 4-4 4-4-4zM12 14l4 4-4 4-4-4zM6 8l4 4-4 4-4-4zM18 8l4 4-4 4-4-4z"/>',
    'group': '<rect x="3" y="3" width="18" height="18" rx="2" stroke-dasharray="3 3"/><rect x="7" y="7" width="6" height="6" rx="1"/><rect x="11" y="11" width="6" height="6" rx="1"/>',
    'layout-grid': '<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
    'align-left': '<path d="M4 2v20"/><rect x="8" y="6" width="12" height="4" rx="1"/><rect x="8" y="14" width="7" height="4" rx="1"/>',
    'align-hcenter': '<path d="M12 2v20"/><rect x="5" y="6" width="14" height="4" rx="1"/><rect x="8" y="14" width="8" height="4" rx="1"/>',
    'align-right': '<path d="M20 2v20"/><rect x="4" y="6" width="12" height="4" rx="1"/><rect x="9" y="14" width="7" height="4" rx="1"/>',
    'align-top': '<path d="M2 4h20"/><rect x="6" y="8" width="4" height="12" rx="1"/><rect x="14" y="8" width="4" height="7" rx="1"/>',
    'align-vcenter': '<path d="M2 12h20"/><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="8" width="4" height="8" rx="1"/>',
    'align-bottom': '<path d="M2 20h20"/><rect x="6" y="4" width="4" height="12" rx="1"/><rect x="14" y="9" width="4" height="7" rx="1"/>',
    'dist-h': '<path d="M4 2v20M20 2v20"/><rect x="9" y="7" width="6" height="10" rx="1"/>',
    'dist-v': '<path d="M2 4h20M2 20h20"/><rect x="7" y="9" width="10" height="6" rx="1"/>',
    'text-left': '<path d="M3 6h18M3 12h12M3 18h15"/>',
    'text-center': '<path d="M3 6h18M6 12h12M4 18h16"/>',
    'text-right': '<path d="M3 6h18M9 12h12M6 18h15"/>',
    'v-top': '<path d="M4 4h16M12 8v12M8 12l4-4 4 4"/>',
    'v-middle': '<path d="M4 12h16M12 3v5M12 16v5"/>',
    'v-bottom': '<path d="M4 20h16M12 4v12M8 12l4 4 4-4"/>',
    'bring-front': '<rect x="8" y="8" width="13" height="13" rx="2" fill="currentColor" fill-opacity=".25"/><path d="M4 16V5a1 1 0 0 1 1-1h11"/>',
    'send-back': '<rect x="3" y="3" width="13" height="13" rx="2"/><path d="M20 8v11a1 1 0 0 1-1 1H8" />',
    'folder': '<path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9L9.6 3.9A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2z"/>',
    'file': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/>',
    'settings': '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 0 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 0 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 0 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 0 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    'more': '<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>',
    'presentation': '<path d="M2 3h20M21 3v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V3M7 21l5-5 5 5"/>',
    'file-text': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M16 13H8M16 17H8M10 9H8"/>',
    'sheet': '<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18M3 15h18M9 9v12M15 9v12"/>',
    'api': '<path d="M4 12h4l3-8 4 16 3-8h2"/>',
    'flip': '<path d="M12 3v18M16 7l4 5-4 5M8 7l-4 5 4 5"/>',
    'crosshair': '<circle cx="12" cy="12" r="9"/><path d="M22 12h-4M6 12H2M12 6V2M12 22v-4"/>',
    'ruler': '<path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.4 2.4 0 0 1 0-3.4l2.6-2.6a2.4 2.4 0 0 1 3.4 0z"/><path d="M14.5 12.5l2-2M11.5 9.5l2-2M8.5 6.5l2-2M17.5 15.5l2-2"/>',
    'calendar': '<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>',
    'clock': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'users': '<path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.9M16 3.1a4 4 0 0 1 0 7.8"/>',
    'user': '<path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/>',
    'building': '<path d="M3 21h18M6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16M9 7h.01M15 7h.01M9 11h.01M15 11h.01M9 15h.01M15 15h.01"/>',
    'home': '<path d="M3 10.5L12 3l9 7.5V21a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    'dollar': '<line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/>',
    'wallet': '<path d="M21 12V7H5a2 2 0 0 1 0-4h14v4"/><path d="M3 5v14a2 2 0 0 0 2 2h16v-5"/><path d="M18 12a2 2 0 0 0 0 4h4v-4z"/>',
    'percent': '<line x1="19" y1="5" x2="5" y2="19"/><circle cx="6.5" cy="6.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/>',
    'trending-up': '<path d="M3 17l6-6 4 4 8-8"/><path d="M14 7h7v7"/>',
    'trending-down': '<path d="M3 7l6 6 4-4 8 8"/><path d="M14 17h7v-7"/>',
    'alert-triangle': '<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>',
    'info': '<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>',
    'mail': '<rect x="2" y="4" width="20" height="16" rx="2"/><path d="M22 7l-10 7L2 7"/>',
    'phone': '<path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.3 1.8.6 2.7a2 2 0 0 1-.5 2.1L8 9.7a16 16 0 0 0 6.3 6.3l1.2-1.2a2 2 0 0 1 2.1-.5c.9.3 1.8.5 2.7.6a2 2 0 0 1 1.7 2z"/>',
    'map-pin': '<path d="M21 10c0 7-9 13-9 13S3 17 3 10a9 9 0 0 1 18 0z"/><circle cx="12" cy="10" r="3"/>',
    'leaf': '<path d="M11 20A7 7 0 0 1 4 13c0-6 7-10 16-10-1 9-5 16-11 16z"/><path d="M4 21c3-6 7-9 12-11"/>',
    'snowflake': '<path d="M12 2v20M4.2 7l15.6 10M19.8 7L4.2 17"/><path d="M9 4l3 3 3-3M9 20l3-3 3 3M4 10l4 2-4 2M20 10l-4 2 4 2"/>',
    'droplets': '<path d="M12 2.7l5.5 6.5a7 7 0 1 1-11 0z"/>',
    'flame': '<path d="M12 22c4.4 0 8-3.6 8-8 0-3-2-5.5-4-7.5-1.2-1.2-2.5-2.5-4-4.5-1.5 2-3.3 3.8-4.5 5.5C5.5 10 4 12 4 14c0 4.4 3.6 8 8 8z"/>',
    'wrench': '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.8-2.8z"/>',
    'hammer': '<path d="M14 4l6 6M17 7l-9 9-4 1 1-4 9-9z"/><path d="M5 21l3-3"/>',
    'truck': '<rect x="1" y="5" width="14" height="12" rx="1"/><path d="M15 9h4l3 3v5h-7z"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="18" r="2"/>',
    'key': '<circle cx="7.5" cy="15.5" r="3.5"/><path d="M10 13L21 2M16 7l3 3M18 5l3 3"/>',
    'umbrella': '<path d="M12 2a10 10 0 0 1 10 10H2A10 10 0 0 1 12 2z"/><path d="M12 12v8a2 2 0 0 0 4 0"/>',
    'camera': '<path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/>',
    'message': '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>',
    'target': '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1"/>',
    'bookmark': '<path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z"/>',
    'award': '<circle cx="12" cy="8" r="6"/><path d="M8.2 13L7 22l5-3 5 3-1.2-9"/>',
    'scale': '<path d="M12 3v18M7 21h10M5 7h14M5 7l-3 7h6zM19 7l-3 7h6z"/>',
    'file-check': '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M9 15l2 2 4-4"/>',
    'check-circle': '<circle cx="12" cy="12" r="10"/><path d="M8 12l2.5 2.5L16 9"/>',
    'x-circle': '<circle cx="12" cy="12" r="10"/><path d="M15 9l-6 6M9 9l6 6"/>',
    'arrow-up': '<path d="M12 19V5M5 12l7-7 7 7"/>',
    'arrow-down': '<path d="M12 5v14M19 12l-7 7-7-7"/>',
    'star': '<path d="M12 2l3.1 6.3 6.9 1-5 4.9 1.2 6.8L12 17.8 5.8 21l1.2-6.8-5-4.9 6.9-1z"/>',
    'briefcase': '<rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 21V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16"/>'
  };
  BP.icon = function (name, sm) {
    return `<svg class="i${sm ? ' sm' : ''}" viewBox="0 0 24 24" aria-hidden="true">${P[name] || P.square}</svg>`;
  };
  BP.iconPath = (name) => P[name] || P.square;
  BP.ICON_LIBRARY = [
    ['chart', 'Chart'], ['kpi', 'KPI'], ['table', 'Table'], ['file-text', 'Document'], ['presentation', 'Presentation'], ['sheet', 'Workbook'],
    ['calendar', 'Calendar'], ['clock', 'Clock'], ['users', 'People'], ['user', 'Person'], ['building', 'Building'], ['home', 'Home'],
    ['dollar', 'Dollar'], ['wallet', 'Wallet'], ['percent', 'Percent'], ['trending-up', 'Trend up'], ['trending-down', 'Trend down'],
    ['shield', 'Shield'], ['lock', 'Lock'], ['key', 'Key'], ['umbrella', 'Insurance'], ['scale', 'Legal'], ['target', 'Target'],
    ['alert-triangle', 'Alert'], ['info', 'Information'], ['check-circle', 'Check'], ['x-circle', 'Error'],
    ['mail', 'Email'], ['phone', 'Phone'], ['message', 'Message'], ['map-pin', 'Location'], ['globe', 'Web'],
    ['leaf', 'Landscape'], ['snowflake', 'Snow'], ['droplets', 'Water'], ['flame', 'Fire'], ['wrench', 'Repair'], ['hammer', 'Construction'], ['truck', 'Delivery'],
    ['camera', 'Camera'], ['bookmark', 'Bookmark'], ['award', 'Award'], ['database', 'Database'], ['link', 'Link'], ['settings', 'Settings'],
    ['sparkles', 'Highlight'], ['star', 'Star'], ['briefcase', 'Business']
  ];
  BP.hydrateIcons = function (root) {
    (root || document).querySelectorAll('[data-icon]').forEach(el => {
      if (el.dataset.iconDone) return;
      el.insertAdjacentHTML('afterbegin', BP.icon(el.dataset.icon, el.hasAttribute('data-sm')));
      el.dataset.iconDone = '1';
    });
  };

  // ---------------------------------------------------------------- utils
  const U = (BP.util = {});
  let seq = 0;
  U.uid = (p) => (p || 'n') + Date.now().toString(36).slice(-4) + (seq++).toString(36) + Math.random().toString(36).slice(2, 5);
  U.clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  U.esc = (s) => String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  U.clone = (o) => JSON.parse(JSON.stringify(o));
  U.slug = (s) => String(s || 'project').toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'project';
  U.ident = (s) => { let x = U.slug(s); if (/^[0-9]/.test(x)) x = 't_' + x; return x; };
  U.round = (v) => Math.round(v * 100) / 100;
  U.debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
  U.download = (content, name, mime) => {
    const blob = content instanceof Blob ? content : new Blob([content], { type: mime || 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a'); a.href = url; a.download = name; document.body.appendChild(a); a.click();
    setTimeout(() => { a.remove(); URL.revokeObjectURL(url); }, 200);
  };
  U.readAs = (file, how) => new Promise((res, rej) => {
    const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej;
    if (how === 'text') r.readAsText(file); else r.readAsDataURL(file);
  });
  U.fileToBase64 = async (file) => String(await U.readAs(file, 'dataurl')).split(',')[1] || '';
  U.copy = (text, label) => {
    const done = () => BP.toast('Copied ' + (label || ''));
    if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(text).then(done, () => fallback());
    else fallback();
    function fallback() { const t = document.createElement('textarea'); t.value = text; document.body.appendChild(t); t.select(); try { document.execCommand('copy'); done(); } catch (e) { BP.toast('Copy failed', true); } t.remove(); }
  };
  U.hexToRgb = (h) => { h = String(h || '').replace('#', ''); if (h.length === 3) h = h.split('').map(c => c + c).join(''); const n = parseInt(h, 16); return isNaN(n) ? [0, 0, 0] : [(n >> 16) & 255, (n >> 8) & 255, n & 255]; };
  U.rgbToHex = (r, g, b) => '#' + [r, g, b].map(v => U.clamp(Math.round(v), 0, 255).toString(16).padStart(2, '0')).join('').toUpperCase();
  U.mix = (a, b, t) => { const x = U.hexToRgb(a), y = U.hexToRgb(b); return U.rgbToHex(x[0] + (y[0] - x[0]) * t, x[1] + (y[1] - x[1]) * t, x[2] + (y[2] - x[2]) * t); };
  U.luma = (h) => { const [r, g, b] = U.hexToRgb(h); return (0.299 * r + 0.587 * g + 0.114 * b) / 255; };
  U.contrastText = (h) => (U.luma(h) > 0.58 ? '#111111' : '#FFFFFF');
  U.isHex = (s) => /^#([0-9a-f]{3}|[0-9a-f]{6})$/i.test(String(s || ''));

  // ---------------------------------------------------------------- UI helpers
  BP.toast = function (msg, err) {
    const box = document.getElementById('toasts');
    const el = document.createElement('div');
    el.className = 'toast' + (err ? ' err' : '');
    el.innerHTML = `<span class="dot"></span><span>${U.esc(msg)}</span>`;
    box.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; setTimeout(() => el.remove(), 250); }, err ? 4200 : 2200);
  };

  let modalDragCleanup = null;
  function enableModalDrag(modal) {
    const head = modal.querySelector('.modal-head');
    if (!head) return;
    head.title = 'Drag to move · double-click to center';
    head.addEventListener('dblclick', e => {
      if (e.target.closest('button, input, textarea, select, a')) return;
      modal.style.transform = '';
      modal.dataset.dragX = '0';
      modal.dataset.dragY = '0';
    });
    head.addEventListener('pointerdown', e => {
      if (e.button !== 0 || e.target.closest('button, input, textarea, select, a')) return;
      e.preventDefault();
      const startX = e.clientX, startY = e.clientY;
      const startDx = Number(modal.dataset.dragX || 0);
      const startDy = Number(modal.dataset.dragY || 0);
      const rect = modal.getBoundingClientRect();
      const baseLeft = rect.left - startDx;
      const baseTop = rect.top - startDy;
      const minDx = 40 - baseLeft;
      const maxDx = innerWidth - 40 - (rect.right - startDx);
      const minDy = 40 - baseTop;
      const maxDy = innerHeight - 40 - (rect.bottom - startDy);
      const move = ev => {
        const dx = Math.max(minDx, Math.min(maxDx, startDx + ev.clientX - startX));
        const dy = Math.max(minDy, Math.min(maxDy, startDy + ev.clientY - startY));
        modal.style.transform = `translate(${dx}px, ${dy}px)`;
        modal.dataset.dragX = String(dx);
        modal.dataset.dragY = String(dy);
      };
      const stop = () => {
        window.removeEventListener('pointermove', move);
        window.removeEventListener('pointerup', stop);
        window.removeEventListener('pointercancel', stop);
        modalDragCleanup = null;
      };
      window.addEventListener('pointermove', move);
      window.addEventListener('pointerup', stop);
      window.addEventListener('pointercancel', stop);
      modalDragCleanup = stop;
    });
  }

  // ---- Modal accessibility state ----
  let modalReturnFocus = null;
  let modalInerted = [];
  const MODAL_FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type=\"hidden\"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex=\"-1\"])';

  /** Make everything outside the dialog unreachable for AT and keyboard. */
  function setBackgroundInert(root, on) {
    if (on) {
      modalInerted = [];
      Array.from(document.body.children).forEach(el => {
        if (el === root) return;
        const was = el.hasAttribute('inert');
        modalInerted.push([el, was]);
        if (!was) el.setAttribute('inert', '');
        el.setAttribute('aria-hidden', 'true');
      });
    } else {
      modalInerted.forEach(([el, was]) => {
        if (!was) el.removeAttribute('inert');
        el.removeAttribute('aria-hidden');
      });
      modalInerted = [];
    }
  }

  BP.modal = function ({ title, body, wide, buttons, onMount, describedBy }) {
    const prevFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    BP.closeModal();
    modalReturnFocus = prevFocus;

    const root = document.createElement('div');
    root.id = 'modal-root';
    const titleId = 'bp-modal-title-' + Date.now().toString(36) + '-' + Math.floor(Math.random() * 1e6).toString(36);
    root.innerHTML = `<div class="modal${wide ? ' wide' : ''}" role="dialog" aria-modal="true" aria-labelledby="${titleId}" tabindex="-1"><div class="modal-head"><span id="${titleId}">${U.esc(title)}</span><button class="icon-btn" data-close type="button" aria-label="Close dialog">${BP.icon('x')}</button></div><div class="modal-body scroll"${describedBy ? ` id="${describedBy}"` : ''}>${body}</div><div class="modal-foot"></div></div>`;
    const foot = root.querySelector('.modal-foot');
    (buttons || [{ label: 'Close' }]).forEach(b => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'btn' + (b.primary ? ' primary' : '') + (b.danger ? ' danger' : '');
      btn.textContent = b.label;
      btn.onclick = () => { const keep = b.onClick && b.onClick(root) === false; if (!keep) BP.closeModal(); };
      foot.appendChild(btn);
    });

    const modal = root.querySelector('.modal');
    const focusables = () => Array.from(modal.querySelectorAll(MODAL_FOCUSABLE))
      .filter(el => !el.hasAttribute('inert') && el.offsetParent !== null);

    // Bubbling phase: inline editors that call stopPropagation on Escape
    // (canvas.js text editing, panels.js rename) keep precedence over closing.
    root.addEventListener('keydown', e => {
      if (e.key === 'Escape') {
        if (e.defaultPrevented) return;
        e.preventDefault();
        BP.closeModal();
        return;
      }
      if (e.key !== 'Tab') return;
      const items = focusables();
      if (!items.length) { e.preventDefault(); modal.focus(); return; }
      const first = items[0], last = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !modal.contains(active))) {
        e.preventDefault(); last.focus();
      } else if (!e.shiftKey && (active === last || !modal.contains(active))) {
        e.preventDefault(); first.focus();
      }
    });

    root.addEventListener('mousedown', e => { if (e.target === root) BP.closeModal(); });
    root.querySelector('[data-close]').onclick = BP.closeModal;
    document.body.appendChild(root);
    setBackgroundInert(root, true);
    if (modal) enableModalDrag(modal);
    if (onMount) onMount(root);

    // Move focus in: first control in the body, else the primary action, else the dialog.
    const bodyItems = Array.from(root.querySelectorAll('.modal-body ' + MODAL_FOCUSABLE))
      .filter(el => el.offsetParent !== null);
    const primary = root.querySelector('.modal-foot .btn.primary');
    const target = bodyItems[0] || primary || modal;
    try { target.focus({ preventScroll: true }); } catch (_) {}

    return root;
  };
  BP.closeModal = function () {
    if (modalDragCleanup) { modalDragCleanup(); modalDragCleanup = null; }
    const m = document.getElementById('modal-root');
    if (m) m.remove();
    setBackgroundInert(null, false);
    const restore = modalReturnFocus;
    modalReturnFocus = null;
    if (restore && restore.isConnected && typeof restore.focus === 'function') {
      try { restore.focus({ preventScroll: true }); } catch (_) {}
    }
  };

  /** Show a dropdown menu. items: {label, icon, kbd, action, disabled} | 'sep' | {header} */
  BP.menu = function (x, y, items) {
    BP.closeMenu();
    const el = document.createElement('div');
    el.className = 'dropdown';
    el.id = 'bp-menu';
    el.innerHTML = items.map((it, i) => {
      if (it === 'sep') return '<div class="sep"></div>';
      if (it.header) return `<div class="label">${U.esc(it.header)}</div>`;
      return `<div class="item${it.disabled ? ' disabled' : ''}" data-i="${i}">${it.icon ? BP.icon(it.icon, true) : '<span style="width:13px"></span>'}<span>${U.esc(it.label)}</span>${it.kbd ? `<span class="kbd">${U.esc(it.kbd)}</span>` : ''}</div>`;
    }).join('');
    document.body.appendChild(el);
    const r = el.getBoundingClientRect();
    el.style.left = Math.min(x, innerWidth - r.width - 8) + 'px';
    el.style.top = Math.min(y, innerHeight - r.height - 8) + 'px';
    el.addEventListener('mousedown', e => e.stopPropagation());
    el.querySelectorAll('.item').forEach(row => row.addEventListener('click', () => {
      const it = items[Number(row.dataset.i)]; BP.closeMenu(); if (it && it.action) it.action();
    }));
    setTimeout(() => document.addEventListener('mousedown', BP.closeMenu, { once: true }), 0);
  };
  BP.closeMenu = function () { const m = document.getElementById('bp-menu'); if (m) m.remove(); };

  // ---------------------------------------------------------------- presets & themes
  BP.PRESETS = {
    'slide-16x9': { label: 'Slide 16:9', w: 1280, h: 720, role: 'slide' },
    'slide-4x3': { label: 'Slide 4:3', w: 960, h: 720, role: 'slide' },
    'letter': { label: 'Letter', w: 816, h: 1056, role: 'page' },
    'letter-landscape': { label: 'Letter landscape', w: 1056, h: 816, role: 'page' },
    'a4': { label: 'A4', w: 794, h: 1123, role: 'page' },
    'a4-landscape': { label: 'A4 landscape', w: 1123, h: 794, role: 'page' },
    'web': { label: 'Web 1440', w: 1440, h: 900, role: 'web' },
    'mobile': { label: 'Mobile', w: 390, h: 844, role: 'web' },
    'sheet': { label: 'Spreadsheet', w: 1280, h: 800, role: 'sheet' },
    'custom': { label: 'Custom', w: 800, h: 600, role: 'board' }
  };
  BP.ROLES = { slide: 'Slide → PPTX', page: 'Page → DOCX', web: 'Web → HTML', sheet: 'Sheet → XLSX', board: 'Board (spec only)' };

  BP.COLOR_KEYS = ['primary', 'secondary', 'accent1', 'accent2', 'accent3', 'accent4', 'accent5', 'accent6', 'dark1', 'light1', 'dark2', 'light2', 'background', 'surface', 'text', 'textMuted', 'border', 'hyperlink', 'success', 'warning', 'danger'];
  BP.TEXT_STYLES = ['title', 'h1', 'h2', 'h3', 'body', 'caption'];

  function makeTheme(id, name, c, fonts, extra) {
    const colors = Object.assign({
      dark1: '#000000', light1: '#FFFFFF', hyperlink: c.secondary, success: '#16A34A', warning: '#F59E0B', danger: '#DC2626'
    }, c);
    colors.accent1 = colors.accent1 || colors.primary;
    colors.accent2 = colors.accent2 || colors.secondary;
    return Object.assign({
      id, name, version: '1.0', description: '', sources: [],
      colors,
      chartPalette: [colors.accent1, colors.accent2, colors.accent3, colors.accent4, colors.accent5, colors.accent6],
      fonts: Object.assign({ heading: 'Segoe UI Semibold', body: 'Segoe UI', mono: 'Consolas' }, fonts),
      typeScale: {
        title: { size: 36, weight: 700, font: 'heading', color: 'token:primary' },
        h1: { size: 24, weight: 700, font: 'heading', color: 'token:primary' },
        h2: { size: 18, weight: 600, font: 'heading', color: 'token:text' },
        h3: { size: 14, weight: 600, font: 'heading', color: 'token:text' },
        body: { size: 11, weight: 400, font: 'body', color: 'token:text' },
        caption: { size: 9, weight: 400, font: 'body', color: 'token:textMuted' }
      },
      spacing: { unit: 8, pageMargin: 72, slideMargin: 48 },
      shapes: { radius: 8, strokeWidth: 1, shadow: false },
      tables: { headerFill: 'token:primary', headerText: '#FFFFFF', zebraFill: 'token:light2', border: 'token:border', fontSize: 10 },
      slide: { w: 1280, h: 720, layouts: ['Title Slide', 'Title and Content', 'Two Content', 'Section Header'] },
      page: { size: 'letter', w: 816, h: 1056, margins: { top: 96, right: 96, bottom: 96, left: 96 } },
      logo: null,
      templates: { pptx: null, docx: null, xlsx: null },
      voice: 'Clear, confident and data-first. Lead with the insight, then the evidence.',
      rules: [
        'Titles use the primary color and the heading font.',
        'Use accent colors only to encode data or status; never for decoration.',
        'Keep at most three accent colors on one slide or page.',
        'Left-align body text; keep generous margins defined by the spacing tokens.'
      ]
    }, extra || {});
  }

  BP.THEME_PRESETS = [
    makeTheme('blueprint-default', 'Blueprint Default', {
      primary: '#1F3A93', secondary: '#2E86DE', accent3: '#10AC84', accent4: '#F79F1F', accent5: '#EE5253', accent6: '#8E44AD',
      dark2: '#1E272E', light2: '#F1F2F6', background: '#FFFFFF', surface: '#F5F7FA', text: '#1E272E', textMuted: '#57606F', border: '#D2DAE2'
    }),
    makeTheme('midnight-exec', 'Midnight Executive', {
      primary: '#38BDF8', secondary: '#818CF8', accent3: '#34D399', accent4: '#FBBF24', accent5: '#F87171', accent6: '#C084FC',
      dark2: '#0F172A', light2: '#1E293B', background: '#0F172A', surface: '#1E293B', text: '#F1F5F9', textMuted: '#94A3B8', border: '#334155'
    }, { heading: 'Segoe UI Semibold', body: 'Segoe UI' }, { tables: { headerFill: 'token:surface', headerText: '#38BDF8', zebraFill: '#162033', border: 'token:border', fontSize: 10 } }),
    makeTheme('evergreen', 'Evergreen Consulting', {
      primary: '#0B5D4B', secondary: '#2A9D8F', accent3: '#E9C46A', accent4: '#F4A261', accent5: '#E76F51', accent6: '#264653',
      dark2: '#1B2A27', light2: '#EEF5F3', background: '#FFFFFF', surface: '#F4F8F7', text: '#1B2A27', textMuted: '#5B6B67', border: '#CFDCD8'
    }, { heading: 'Georgia', body: 'Calibri' }),
    makeTheme('crimson-corp', 'Crimson Corporate', {
      primary: '#B91C1C', secondary: '#1F2937', accent3: '#6B7280', accent4: '#F59E0B', accent5: '#059669', accent6: '#2563EB',
      dark2: '#111827', light2: '#F3F4F6', background: '#FFFFFF', surface: '#F9FAFB', text: '#111827', textMuted: '#6B7280', border: '#E5E7EB'
    }, { heading: 'Arial', body: 'Arial' })
  ];
  BP.defaultTheme = () => U.clone(BP.THEME_PRESETS[0]);

  // ---------------------------------------------------------------- token resolution
  const T = (BP.tokens = {});
  T.theme = () => (BP.state && BP.state.doc && BP.state.doc.theme) || BP.THEME_PRESETS[0];
  T.color = function (v, theme) {
    theme = theme || T.theme();
    if (v == null || v === '') return 'transparent';
    if (typeof v === 'string' && v.startsWith('token:')) {
      const k = v.slice(6);
      return (theme.colors && theme.colors[k]) || '#FF00FF';
    }
    return v;
  };
  T.font = function (v, theme) {
    theme = theme || T.theme();
    if (!v) return theme.fonts.body;
    if (typeof v === 'string' && v.startsWith('token:')) return theme.fonts[v.slice(6)] || theme.fonts.body;
    return v;
  };
  T.cssFont = (fam) => {
    const clean = String(fam).replace(/['"]/g, '');
    if (clean.toLowerCase() === 'century new gothic') {
      return "'Century New Gothic', 'URW Gothic', 'Century Gothic', 'Segoe UI', system-ui, sans-serif";
    }
    return `'${clean}', 'Segoe UI', system-ui, sans-serif`;
  };
  /** Rasterize a library icon to PNG so PDF/PPTX/DOCX exports stay self-contained. */
  BP.iconPng = function (n) {
    return new Promise((resolve) => {
      const color = T.color(n.color || 'token:primary');
      const body = BP.iconPath(n.icon || 'chart');
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="${color}" stroke-width="${n.iconStroke || 2}" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
      const img = new Image();
      img.onload = () => {
        try {
          const canvas = document.createElement('canvas');
          canvas.width = 256;
          canvas.height = 256;
          canvas.getContext('2d').drawImage(img, 0, 0, 256, 256);
          resolve(canvas.toDataURL('image/png'));
        } catch (e) {
          resolve('');
        }
      };
      img.onerror = () => resolve('');
      img.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
    });
  };
  /** Resolved text style for a node: explicit node value → theme typeScale[textStyle] → defaults. */
  T.text = function (n, theme) {
    theme = theme || T.theme();
    const ts = (n.textStyle && theme.typeScale && theme.typeScale[n.textStyle]) || null;
    const pick = (v, d) => (v === null || v === undefined || v === '' ? d : v);
    const size = pick(n.fontSize, ts ? Math.round(ts.size * 4 / 3) : 16);
    const weight = pick(n.fontWeight, ts ? ts.weight : 400);
    const fam = pick(n.fontFamily, ts ? 'token:' + ts.font : 'token:body');
    const color = pick(n.color, ts ? ts.color : 'token:text');
    return {
      size, weight, italic: !!n.italic, underline: !!n.underline, family: T.font(fam, theme), color: T.color(color, theme),
      align: n.align || 'left', valign: n.valign || 'top', lineHeight: pick(n.lineHeight, 1.25)
    };
  };
  T.params = function (s) {
    const doc = BP.state && BP.state.doc;
    if (!doc || typeof s !== 'string' || s.indexOf('{{') < 0) return s;
    return s.replace(/\{\{\s*([\w.]+)\s*\}\}/g, (m, k) => {
      if (k === 'today') return new Date().toISOString().slice(0, 10);
      if (k === 'meta.name') return doc.meta.name;
      const p = (doc.params || []).find(x => x.name === k);
      return p ? String(p.default) : m;
    });
  };

  // ---------------------------------------------------------------- node factories
  const N = (BP.nodes = {});
  N.base = (type, extra) => Object.assign({
    id: U.uid('n'), type, name: type[0].toUpperCase() + type.slice(1), x: 0, y: 0, w: 100, h: 100, rotation: 0,
    opacity: 1, visible: true, locked: false, fill: 'token:surface', stroke: 'transparent', strokeWidth: 1, radius: 0, shadow: false,
    text: '', textStyle: null, fontFamily: null, fontSize: null, fontWeight: null, italic: false, underline: false, color: null,
    nameCustom: false, icon: null, iconStroke: 2,
    align: 'left', valign: 'top', lineHeight: null, intent: '', bind: null, aiText: null
  }, extra || {});
  N.make = function (type, x, y, w, h) {
    const th = T.theme();
    const r = (th.shapes && th.shapes.radius) || 8;
    switch (type) {
      case 'rect': return N.base('rect', { name: 'Rectangle', x, y, w: w || 200, h: h || 120, fill: 'token:surface', stroke: 'token:border', radius: r, valign: 'middle' });
      case 'ellipse': return N.base('ellipse', { name: 'Ellipse', x, y, w: w || 120, h: h || 120, fill: 'token:accent2', stroke: 'transparent', align: 'center', valign: 'middle' });
      case 'line': return N.base('line', { name: 'Line', x, y, w: w || 200, h: h || 0, fill: 'transparent', stroke: 'token:border', strokeWidth: 2, flipY: false, arrowStart: false, arrowEnd: false });
      case 'arrow': return N.base('line', { name: 'Arrow', x, y, w: w || 200, h: h || 0, fill: 'transparent', stroke: 'token:primary', strokeWidth: 2, flipY: false, arrowStart: false, arrowEnd: true });
      case 'text': return N.base('text', { name: 'Text', x, y, w: w || 280, h: h || 40, fill: 'transparent', text: 'Type something', textStyle: 'body' });
      case 'image': return N.base('image', { name: 'Image', x, y, w: w || 240, h: h || 160, fill: 'transparent', src: '', fit: 'cover', radius: 0 });
      case 'icon': return N.base('icon', { name: 'Icon', x, y, w: w || 72, h: h || 72, fill: 'transparent', src: '', icon: 'chart', color: 'token:primary', iconStroke: 2 });
      case 'kpi': return N.base('kpi', { name: 'KPI', x, y, w: w || 240, h: h || 120, fill: 'token:surface', stroke: 'token:border', radius: r, text: '94.2%', sub: 'Metric label', delta: '+2.1%', trend: 'up', fontSize: 36, fontWeight: 700, color: 'token:primary', valign: 'middle' });
      case 'chart': return N.base('chart', { name: 'Chart', x, y, w: w || 440, h: h || 260, fill: 'token:background', stroke: 'token:border', radius: r, text: 'Chart title', textStyle: 'h3', chartType: 'column', showLegend: true, showValues: false, data: { categories: ['Q1', 'Q2', 'Q3', 'Q4'], series: [{ name: 'Actual', values: [42, 55, 61, 73], color: null }, { name: 'Target', values: [50, 52, 58, 65], color: null }] } });
      case 'table': return N.base('table', { name: 'Table', x, y, w: w || 440, h: h || 200, fill: 'token:background', stroke: 'token:border', radius: 0, text: 'Table title', textStyle: 'h3', columns: ['Division', 'Headcount', 'Retention'], rows: [['Operations', '1,820', '92.1%'], ['Sales', '1,140', '88.4%'], ['Engineering', '960', '94.7%'], ['Support', '900', '90.2%']], headerFill: null, headerColor: null, zebra: true, fontSize: 12 });
      case 'note': return N.base('note', { name: 'Note', x, y, w: w || 220, h: h || 140, fill: '#FFE08A', stroke: 'transparent', radius: 4, text: 'Designer note for the AI / developer…', color: '#3D2E00', fontSize: 13, shadow: true });
      default: return N.base('rect', { x, y, w: w || 100, h: h || 100 });
    }
  };
  /** Classify image/chart AI/Developer intents for the canvas, inspector, and Build.
   * Returns: '' | 'build' (deterministic Build handler) | 'ai' (needs agent) | 'applied'.
   */
  BP.intent = {
    classify(n) {
      if (!n || !['image', 'chart'].includes(n.type)) return '';
      if (String(n.intentStatus || '').toLowerCase() === 'applied') return 'applied';
      const text = String(n.intent || '').trim();
      if (!text) return '';
      const match = text.match(/\breplace\s+(?:this\s+)?chart\s+with\s+(?:a\s+)?(?:new\s+)?chart\s+(?:of|on|for)\s+(.+?)(?:\s+(?:from|for)\s+(\d{4})\s*[-–]\s*(\d{4}))?\s*[.!]?\s*$/i);
      if (match && /cpi/i.test(match[1]) && /philadelphia/i.test(match[1])) return 'build';
      return 'ai';
    },
    isVisualIntent(n) {
      return !!this.classify(n);
    }
  };

  N.frame = function (preset, x, y, name) {
    const p = BP.PRESETS[preset] || BP.PRESETS['slide-16x9'];
    return { id: U.uid('f'), type: 'frame', name: name || p.label, x, y, w: p.w, h: p.h, fill: 'token:background', role: p.role, preset, clip: true, notes: '', visible: true, locked: false, export: { pdf: true, pptx: true, docx: true, html: true, xlsx: true }, children: [] };
  };

  // ---------------------------------------------------------------- documents
  BP.newDoc = function (name) {
    const pg = { id: U.uid('pg'), name: 'Page 1', nodes: [] };
    const f = N.frame('slide-16x9', 0, 0, 'Slide 1');
    pg.nodes.push(f);
    return {
      schema: 'blueprint-studio/2',
      meta: { name: name || 'Untitled Blueprint', slug: U.slug(name || 'untitled_blueprint'), version: '1.0.0', author: '', description: '', updated: new Date().toISOString() },
      brief: { idea: '', audience: '', tone: '', aiRules: '', notes: '' },
      params: [],
      theme: BP.defaultTheme(),
      pages: [pg],
      components: [],
      pipeline: { engine: 'duckdb', nodes: [], edges: [] },
      outputs: { pdf: { enabled: true }, pptx: { enabled: true }, docx: { enabled: true }, xlsx: { enabled: true }, html: { enabled: true }, markdown: { enabled: true } }
    };
  };

  BP.starterDoc = function () {
    const d = BP.newDoc('Workforce Intelligence Brief');
    d.meta.description = 'Monthly executive workforce package compiled from HRIS extracts.';
    d.brief = {
      idea: 'Turn monthly HRIS extracts into a consistent, board-ready executive package across slides, a Word report, a PDF, an Excel workbook and a web page, all generated from one blueprint in the corporate theme.',
      audience: 'Executive leadership team and HR business partners',
      tone: 'Confident, concise, data-first',
      aiRules: '1. Preserve frame layout and layer hierarchy exactly as specified.\n2. All colors and fonts must come from THEME.md tokens; never hard-code.\n3. Bound KPIs, tables and charts must be filled from pipeline datasets, never typed by hand.\n4. Scripts are local-first: pathlib paths and CLI parameters only.',
      notes: ''
    };
    d.params = [
      { name: 'report_month', type: 'string', default: '2026-11', description: 'Reporting period (YYYY-MM)' },
      { name: 'input_dir', type: 'string', default: 'data', description: 'Folder containing HRIS extracts' }
    ];
    const pg = d.pages[0];
    pg.name = 'Executive Deck';
    const make = N.make;
    const cover = N.frame('slide-16x9', 0, 0, 'Cover');
    cover.fill = 'token:primary';
    cover.children = [
      Object.assign(make('rect', 0, 600, 1280, 120), { name: 'Footer band', fill: 'token:dark2', stroke: 'transparent', radius: 0 }),
      Object.assign(make('text', 80, 220, 900, 90), { name: 'Title', text: 'Workforce Intelligence Brief', textStyle: 'title', fontSize: 60, color: '#FFFFFF' }),
      Object.assign(make('text', 80, 320, 900, 40), { name: 'Subtitle', text: 'Executive summary · {{report_month}}', textStyle: 'h2', color: 'token:light2' }),
      Object.assign(make('line', 80, 390, 160, 0), { name: 'Accent rule', stroke: 'token:accent3', strokeWidth: 4 }),
      Object.assign(make('text', 80, 640, 700, 30), { name: 'Footer text', text: 'Confidential · Prepared by People Analytics', textStyle: 'caption', color: '#FFFFFF' })
    ];
    const dash = N.frame('slide-16x9', 1400, 0, 'KPI Dashboard');
    dash.notes = 'Lead with retention; call out Sales as the watch item.';
    const kpi = (x, name, val, label, delta, trend, col, bind) => Object.assign(make('kpi', x, 130, 360, 140), { name, text: val, sub: label, delta, trend, color: col, bind, intent: 'Bound KPI — value computed by the data pipeline.' });
    dash.children = [
      Object.assign(make('text', 60, 40, 900, 56), { name: 'Slide title', text: 'Workforce at a glance', textStyle: 'h1', fontSize: 40 }),
      kpi(60, 'KPI · Headcount', '4,820', 'Active headcount', '+3.2% YoY', 'up', 'token:primary', { dataset: 'division_scorecard', column: 'headcount', agg: 'sum', format: '{:,.0f}' }),
      kpi(460, 'KPI · Retention', '91.4%', 'Annualized retention', '+180 bps', 'up', 'token:accent3', { dataset: 'division_scorecard', column: 'retention', agg: 'avg', format: '{:.1%}' }),
      kpi(860, 'KPI · Internal fill', '38.2%', 'Internal fill rate', '-0.8 pts', 'down', 'token:accent4', null),
      Object.assign(make('chart', 60, 300, 640, 360), { name: 'Attrition trend', text: 'Monthly attrition (%)', chartType: 'line', data: { categories: ['Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov'], series: [{ name: 'Voluntary', values: [1.4, 1.6, 1.3, 1.2, 1.1, 1.0], color: null }, { name: 'Involuntary', values: [0.5, 0.4, 0.6, 0.5, 0.4, 0.4], color: null }] }, bind: { dataset: 'attrition_trend', categoryColumn: 'month', valueColumns: ['voluntary', 'involuntary'] } }),
      Object.assign(make('table', 730, 300, 490, 360), { name: 'Division scorecard', text: 'Division scorecard', bind: { dataset: 'division_scorecard', columns: ['division', 'headcount', 'retention'], limit: 10 } })
    ];
    const ins = N.frame('slide-16x9', 2800, 0, 'Insights & Actions');
    ins.children = [
      Object.assign(make('text', 60, 40, 900, 56), { name: 'Slide title', text: 'Insights & recommended actions', textStyle: 'h1', fontSize: 40 }),
      Object.assign(make('rect', 60, 140, 360, 420), { name: 'Insight card 1', text: '01  Retention is at a 3-year high, driven by internal mobility.', textStyle: 'h3', valign: 'top' }),
      Object.assign(make('rect', 460, 140, 360, 420), { name: 'Insight card 2', text: '02  Sales attrition is 2.4 pts above target; focus on first-year reps.', textStyle: 'h3', valign: 'top' }),
      Object.assign(make('rect', 860, 140, 360, 420), { name: 'Insight card 3', text: '03  Expand the internal talent marketplace to Support and Ops.', textStyle: 'h3', valign: 'top' }),
      Object.assign(make('arrow', 420, 350, 40, 0), { name: 'Flow arrow 1' }),
      Object.assign(make('arrow', 820, 350, 40, 0), { name: 'Flow arrow 2' }),
      Object.assign(make('note', 960, 590, 260, 100), { name: 'AI note', text: 'AI: write each insight from the pipeline datasets; keep to one sentence.' })
    ];
    pg.nodes = [cover, dash, ins];

    const pg2 = { id: U.uid('pg'), name: 'Report & Workbook', nodes: [] };
    const rp = N.frame('letter', 0, 0, 'Report · Page 1');
    rp.children = [
      Object.assign(make('text', 72, 72, 672, 50), { name: 'Report title', text: 'Workforce Intelligence Report', textStyle: 'title' }),
      Object.assign(make('text', 72, 130, 672, 30), { name: 'Period', text: 'Reporting period: {{report_month}}', textStyle: 'caption' }),
      Object.assign(make('text', 72, 180, 672, 40), { name: 'H1 summary', text: 'Executive summary', textStyle: 'h1' }),
      Object.assign(make('text', 72, 230, 672, 110), { name: 'Summary body', text: 'Headcount grew 3.2% year over year while annualized retention reached 91.4%. Internal mobility filled 38% of open roles, saving an estimated $1.4M in recruiting costs.', textStyle: 'body' }),
      Object.assign(make('kpi', 72, 360, 210, 110), { name: 'KPI · Headcount', text: '4,820', sub: 'Headcount', delta: '+3.2%', fontSize: 28, bind: { dataset: 'division_scorecard', column: 'headcount', agg: 'sum', format: '{:,.0f}' } }),
      Object.assign(make('kpi', 303, 360, 210, 110), { name: 'KPI · Retention', text: '91.4%', sub: 'Retention', delta: '+180 bps', fontSize: 28, color: 'token:accent3' }),
      Object.assign(make('kpi', 534, 360, 210, 110), { name: 'KPI · Fill', text: '38.2%', sub: 'Internal fill', delta: '-0.8 pts', trend: 'down', fontSize: 28, color: 'token:accent4' }),
      Object.assign(make('text', 72, 500, 672, 36), { name: 'H1 divisions', text: 'Division detail', textStyle: 'h1' }),
      Object.assign(make('table', 72, 545, 672, 220), { name: 'Division table', text: 'Division scorecard', bind: { dataset: 'division_scorecard', columns: ['division', 'headcount', 'retention'], limit: 10 } }),
      Object.assign(make('chart', 72, 790, 672, 200), { name: 'Headcount chart', text: 'Headcount by division', chartType: 'bar', data: { categories: ['Operations', 'Sales', 'Engineering', 'Support'], series: [{ name: 'Headcount', values: [1820, 1140, 960, 900], color: null }] } })
    ];
    const sh = N.frame('sheet', 1000, 0, 'Workbook');
    sh.children = [
      Object.assign(make('text', 40, 30, 800, 44), { name: 'Sheet title', text: 'Workforce data workbook', textStyle: 'h1' }),
      Object.assign(make('table', 40, 100, 760, 300), { name: 'Scorecard data', text: 'Division scorecard', bind: { dataset: 'division_scorecard', limit: 100 } }),
      Object.assign(make('note', 840, 100, 300, 140), { name: 'Workbook note', text: 'Each table becomes its own sheet with header styling, filters and frozen panes.' })
    ];
    pg2.nodes = [rp, sh];
    d.pages.push(pg2);

    d.pipeline = {
      engine: 'duckdb',
      nodes: [
        { id: 'p1', kind: 'extract', op: 'inline', name: 'employees_raw', x: 40, y: 120, note: 'Swap for csv/parquet in production', config: { columns: ['id', 'division', 'hire_date', 'term_date', 'active', 'month'], rows: [[1, 'Operations', '2021-03-01', null, true, '2026-11'], [2, 'Sales', '2022-06-15', '2026-09-30', false, '2026-09'], [3, 'Engineering', '2020-01-10', null, true, '2026-11'], [4, 'Support', '2023-02-01', null, true, '2026-11'], [5, 'Sales', '2024-05-20', null, true, '2026-11'], [6, 'Operations', '2019-11-11', '2026-10-15', false, '2026-10']] } },
        { id: 'p2', kind: 'quality', op: 'validate', name: 'employees_checked', x: 300, y: 120, config: { rules: [{ column: 'id', check: 'unique', arg: '' }, { column: 'division', check: 'not_null', arg: '' }], onFail: 'warn' } },
        { id: 'p3', kind: 'transform', op: 'aggregate', name: 'division_rollup', x: 560, y: 40, config: { groupBy: 'division', measures: 'COUNT(*) AS headcount, AVG(CASE WHEN active THEN 1.0 ELSE 0.0 END) AS retention' } },
        { id: 'p4', kind: 'transform', op: 'sql', name: 'attrition_by_month', x: 560, y: 220, config: { sql: "SELECT month, AVG(CASE WHEN NOT active THEN 100.0 ELSE 0 END) AS voluntary, 0.4 AS involuntary FROM {{input}} GROUP BY month ORDER BY month" } },
        { id: 'p5', kind: 'publish', op: 'dataset', name: 'division_scorecard', x: 830, y: 40, config: {} },
        { id: 'p6', kind: 'publish', op: 'dataset', name: 'attrition_trend', x: 830, y: 220, config: {} },
        { id: 'p7', kind: 'load', op: 'write_csv', name: 'scorecard_csv', x: 1090, y: 40, config: { path: 'out/division_scorecard_${report_month}.csv' } }
      ],
      edges: [
        { id: 'e1', from: 'p1', to: 'p2' }, { id: 'e2', from: 'p2', to: 'p3' }, { id: 'e3', from: 'p2', to: 'p4' },
        { id: 'e4', from: 'p3', to: 'p5' }, { id: 'e5', from: 'p4', to: 'p6' }, { id: 'e6', from: 'p5', to: 'p7' }
      ]
    };
    return d;
  };

  /** Fill missing fields on a loaded doc so older/partial files work. */
  BP.normalizeDoc = function (d) {
    const base = BP.newDoc(d && d.meta && d.meta.name);
    d = Object.assign({}, base, d || {});
    d.meta = Object.assign({}, base.meta, d.meta);
    d.brief = Object.assign({}, base.brief, d.brief);
    d.theme = Object.assign(BP.defaultTheme(), d.theme || {});
    d.theme.colors = Object.assign({}, BP.defaultTheme().colors, d.theme.colors);
    d.theme.typeScale = Object.assign({}, BP.defaultTheme().typeScale, d.theme.typeScale);
    d.pipeline = Object.assign({ engine: 'duckdb', nodes: [], edges: [] }, d.pipeline);
    d.outputs = Object.assign({}, base.outputs, d.outputs);
    d.params = d.params || [];
    d.components = d.components || [];
    if (!Array.isArray(d.pages) || !d.pages.length) d.pages = base.pages;
    const fix = (n) => {
      if (n.visible === undefined) n.visible = true;
      if (n.type === 'frame' || n.type === 'group') { n.children = n.children || []; n.children.forEach(fix); }
      if (n.type === 'frame') n.export = Object.assign({ pdf: true, pptx: true, docx: true, html: true, xlsx: true }, n.export);
    };
    d.pages.forEach(p => (p.nodes = p.nodes || []).forEach(fix));
    return d;
  };

  // ---------------------------------------------------------------- state
  BP.state = {
    doc: null,
    ui: {
      ws: 'workbench', pageId: null, selection: [], tool: 'select', framePreset: 'slide-16x9',
      zoom: 0.5, panX: 80, panY: 80, enteredGroup: null, leftTab: 'layers', rightTab: 'design',
      showGrid: false, snap: true, expanded: {}, flowSel: null, flowSelSet: [], uiTheme: 'dark',
      referenceMode: 'blueprint', referenceOpacity: 0.5
    },
    engine: { online: false, caps: {}, base: '' },
    manifest: null
  };
  const S = BP.state;

  // events
  const listeners = {};
  BP.on = (ev, fn) => { (listeners[ev] = listeners[ev] || []).push(fn); };
  BP.emit = (ev, data) => { (listeners[ev] || []).forEach(fn => { try { fn(data); } catch (e) { console.error(e); } }); };

  BP.page = () => S.doc.pages.find(p => p.id === S.ui.pageId) || S.doc.pages[0];

  // index: id -> { node, parent (node|null), list (array containing node), frame (top frame|null) }
  let index = new Map();
  BP.reindex = function () {
    index = new Map();
    const walk = (list, parent, frame) => list.forEach(n => {
      index.set(n.id, { node: n, parent, list, frame: frame || (n.type === 'frame' ? null : frame) });
      if (n.children) walk(n.children, n, n.type === 'frame' ? n : frame);
    });
    walk(BP.page().nodes, null, null);
  };
  BP.find = (id) => index.get(id);
  BP.node = (id) => { const r = index.get(id); return r ? r.node : null; };
  BP.allNodes = () => Array.from(index.values()).map(r => r.node);
  /** Absolute (world) bounds of a node. */
  BP.abs = function (n) {
    const r = index.get(n.id);
    if (!r) return { x: n.x, y: n.y, w: n.w, h: n.h };
    const f = r.frame;
    return f ? { x: f.x + n.x, y: f.y + n.y, w: n.w, h: n.h } : { x: n.x, y: n.y, w: n.w, h: n.h };
  };
  /** Recompute group bounds from children (frame-local). */
  BP.fitGroup = function (g) {
    if (!g || g.type !== 'group' || !g.children.length) return;
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    g.children.forEach(c => { if (c.type === 'group') BP.fitGroup(c); x1 = Math.min(x1, c.x); y1 = Math.min(y1, c.y); x2 = Math.max(x2, c.x + c.w); y2 = Math.max(y2, c.y + c.h); });
    g.x = x1; g.y = y1; g.w = x2 - x1; g.h = y2 - y1;
  };
  BP.fitAncestors = function (id) {
    let r = index.get(id);
    while (r && r.parent && r.parent.type === 'group') { BP.fitGroup(r.parent); r = index.get(r.parent.id); }
  };
  BP.datasets = () => (S.doc.pipeline.nodes || []).filter(n => n.op === 'dataset').map(n => n.name);

  // ---------------------------------------------------------------- history
  const H = { stack: [], idx: -1, max: 120 };
  BP.history = H;
  BP.commit = function (label) {
    S.doc.meta.updated = new Date().toISOString();
    const snap = JSON.stringify(S.doc);
    if (H.stack[H.idx] && H.stack[H.idx].snap === snap) return;
    H.stack = H.stack.slice(0, H.idx + 1);
    H.stack.push({ snap, label: label || 'Edit' });
    if (H.stack.length > H.max) H.stack.shift();
    H.idx = H.stack.length - 1;
    BP.save();
    BP.emit('history');
  };
  function restore(i) {
    H.idx = i;
    S.doc = JSON.parse(H.stack[i].snap);
    if (!S.doc.pages.some(p => p.id === S.ui.pageId)) S.ui.pageId = S.doc.pages[0].id;
    BP.reindex();
    S.ui.selection = S.ui.selection.filter(id => BP.node(id));
    BP.save();
    BP.emit('doc');
    BP.emit('history');
  }
  BP.undo = () => { if (H.idx > 0) { restore(H.idx - 1); BP.toast('Undo: ' + H.stack[H.idx + 1].label); } };
  BP.redo = () => { if (H.idx < H.stack.length - 1) { restore(H.idx + 1); BP.toast('Redo: ' + H.stack[H.idx].label); } };
  BP.resetHistory = () => { H.stack = []; H.idx = -1; BP.commit('Open'); };

  // ---------------------------------------------------------------- persistence
  const KEY = 'blueprint_studio_v2';
  BP.save = U.debounce(() => {
    try { localStorage.setItem(KEY, JSON.stringify({ doc: S.doc, pageId: S.ui.pageId, uiTheme: S.ui.uiTheme })); } catch (e) { /* quota */ }
  }, 300);
  BP.load = function () {
    try {
      const raw = localStorage.getItem(KEY);
      if (raw) {
        const o = JSON.parse(raw);
        if (o.doc && o.doc.pages) { S.doc = BP.normalizeDoc(o.doc); S.ui.pageId = o.pageId; S.ui.uiTheme = o.uiTheme || 'dark'; return true; }
      }
    } catch (e) { /* ignore */ }
    return false;
  };
  BP.setDoc = function (doc) {
    S.doc = BP.normalizeDoc(doc);
    const wbId = S.doc && S.doc.meta && S.doc.meta.workbench && S.doc.meta.workbench.project_id;
    if (S.manifest && S.manifest.project_id !== wbId) S.manifest = null;
    S.ui.pageId = S.doc.pages[0].id;
    S.ui.selection = [];
    S.ui.enteredGroup = null;
    BP.reindex();
    BP.resetHistory();
    BP.emit('doc');
  };

  // ---------------------------------------------------------------- engine API
  BP.api = async function (path, body, opts) {
    opts = opts || {};
    const url = S.engine.base + path;
    const method = opts.method || (body === undefined ? 'GET' : 'POST');
    const init = body === undefined
      ? { method }
      : { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const res = await fetch(url, init);
    if (opts.blob) { if (!res.ok) throw new Error('HTTP ' + res.status); return res.blob(); }
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) throw new Error((data && data.error) || ('HTTP ' + res.status));
    return data;
  };
  BP.checkEngine = async function () {
    const candidates = location.protocol.startsWith('http') ? ['', 'http://127.0.0.1:8765'] : ['http://127.0.0.1:8765', 'http://localhost:8765'];
    for (const base of candidates) {
      try {
        const ctl = new AbortController(); const t = setTimeout(() => ctl.abort(), 1500);
        const r = await fetch(base + '/api/health', { signal: ctl.signal }); clearTimeout(t);
        if (r.ok) { const j = await r.json(); S.engine = { online: true, caps: j.capabilities || {}, base, version: j.version, airflowEnabled: j.airflow_enabled !== false }; BP.emit('engine'); return true; }
      } catch (e) { /* try next */ }
    }
    S.engine = { online: false, caps: {}, base: '' };
    BP.emit('engine');
    return false;
  };
  BP.requireEngine = function (what) {
    if (S.engine.online) return true;
    BP.modal({
      title: 'Python engine not running',
      body: `<p>${U.esc(what || 'This action')} needs the local Python engine.</p>
        <p>Start it from the project folder:</p>
        <pre class="code" style="background:var(--panel-2);border-radius:8px">start_studio.bat\n\n:: or\ncd engine\npython -m blueprint_studio serve --open</pre>
        <p class="hint">Then open <b>http://127.0.0.1:8765</b> (the studio is served by the engine) or click the engine pill to re-check.</p>`,
      buttons: [{ label: 'Re-check', primary: true, onClick: () => { BP.checkEngine().then(ok => BP.toast(ok ? 'Engine connected' : 'Engine still offline', !ok)); } }, { label: 'Close' }]
    });
    return false;
  };

  // ---------------------------------------------------------------- tiny markdown renderer
  BP.markdown = function (md) {
    const esc = U.esc;
    const inline = (s) => esc(s)
      .replace(/`([^`]+)`/g, (m, c) => {
        const hex = /^#[0-9a-f]{6}$/i.test(c) ? `<span class="sw" style="background:${c}"></span>` : '';
        return `${hex}<code>${c}</code>`;
      })
      .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, '$1<i>$2</i>')
      .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
    const lines = String(md || '').replace(/\r/g, '').split('\n');
    let out = '', i = 0, inFront = false;
    if (lines[0] === '---') { inFront = true; i = 1; out += '<pre><code>'; while (i < lines.length && lines[i] !== '---') { out += esc(lines[i]) + '\n'; i++; } out += '</code></pre>'; i++; }
    while (i < lines.length) {
      const l = lines[i];
      if (/^```/.test(l)) { const lang = l.slice(3).trim(); let buf = ''; i++; while (i < lines.length && !/^```/.test(lines[i])) { buf += lines[i] + '\n'; i++; } i++; out += `<pre data-lang="${esc(lang)}"><code>${esc(buf)}</code></pre>`; continue; }
      const h = l.match(/^(#{1,6})\s+(.*)$/); if (h) { out += `<h${h[1].length}>${inline(h[2])}</h${h[1].length}>`; i++; continue; }
      if (/^\s*\|/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
        const cells = (s) => s.trim().replace(/^\||\|$/g, '').split('|').map(c => c.trim());
        let t = '<table><thead><tr>' + cells(l).map(c => `<th>${inline(c)}</th>`).join('') + '</tr></thead><tbody>';
        i += 2;
        while (i < lines.length && /^\s*\|/.test(lines[i])) { t += '<tr>' + cells(lines[i]).map(c => `<td>${inline(c)}</td>`).join('') + '</tr>'; i++; }
        out += t + '</tbody></table>'; continue;
      }
      if (/^\s*[-*]\s+/.test(l)) { out += '<ul>'; while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) { out += `<li>${inline(lines[i].replace(/^\s*[-*]\s+/, ''))}</li>`; i++; } out += '</ul>'; continue; }
      if (/^\s*\d+\.\s+/.test(l)) { out += '<ol>'; while (i < lines.length && /^\s*\d+\.\s+/.test(lines[i])) { out += `<li>${inline(lines[i].replace(/^\s*\d+\.\s+/, ''))}</li>`; i++; } out += '</ol>'; continue; }
      if (/^>\s?/.test(l)) { let buf = ''; while (i < lines.length && /^>\s?/.test(lines[i])) { buf += inline(lines[i].replace(/^>\s?/, '')) + ' '; i++; } out += `<blockquote>${buf}</blockquote>`; continue; }
      if (/^---+$/.test(l.trim())) { out += '<hr/>'; i++; continue; }
      if (!l.trim()) { i++; continue; }
      let buf = ''; while (i < lines.length && lines[i].trim() && !/^(#|```|\s*[-*]\s|\s*\d+\.\s|>|\s*\|)/.test(lines[i])) { buf += inline(lines[i]) + ' '; i++; }
      out += `<p>${buf}</p>`;
    }
    return out;
  };
  /** Parse the machine-readable JSON block out of a THEME.md. */
  BP.parseThemeMarkdown = function (md) {
    const m = String(md).match(/##\s*Machine-Readable Tokens[\s\S]*?```json\s*([\s\S]*?)```/i);
    if (!m) throw new Error('No "## Machine-Readable Tokens" JSON block found');
    return JSON.parse(m[1]);
  };
})();
