module.exports = {
  reactStrictMode: false,
  swcMinify: true,
  compress: true,
  experimental: {
    externalDir: true,
  },
  async headers() {
    return [{
      source: '/api/:path*',
      headers: [
        { key: 'Access-Control-Allow-Origin', value: '*' },
        { key: 'Access-Control-Allow-Methods', value: 'GET,POST,OPTIONS' },
        { key: 'Access-Control-Allow-Headers', value: 'Authorization,Content-Type' },
      ],
    }];
  },
};
