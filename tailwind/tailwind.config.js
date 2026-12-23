// Settings for scripts/build_css.py, which turns the Tailwind classes used on
// the site into static/css/site.css.

// Colours come from CSS variables, so a theme can change them without a build.
const shades = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900];
const palette = (name) => Object.fromEntries(
  shades.map((shade) => [shade, `rgb(var(--color-${name}-${shade}) / <alpha-value>)`]),
);

module.exports = {
  // Every file that names a class. Tailwind reads them as plain text, so write
  // class names out in full: "bg-" + colour finds nothing.
  content: {
    relative: true,
    files: [
      '../templates/**/*.html',
      '../themes/*/templates/**/*.html',
      '../static/js/**/*.js',
      '../apps/*/forms.py',
      '../apps/*/embeds.py',
      '../apps/*/templatetags/*.py',
    ],
  },
  theme: {
    extend: {
      colors: { brand: palette('brand'), ink: palette('ink') },
      fontFamily: {
        sans: ['var(--font-sans)'],
        display: ['var(--font-display)'],
      },
    },
  },
};
