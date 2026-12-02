/* Runtime configuration. Replace at deploy time without rebuilding. */
window.__GEOTWIN_CONFIG__ = Object.assign(
  {
    apiBaseUrl: '',
    wsBaseUrl: '',
    apiKey: '',
    appName: 'GeoTwin AI',
    demoModelUrl: '/models/demo/metadata.json',
  },
  window.__GEOTWIN_CONFIG__ || {},
);
