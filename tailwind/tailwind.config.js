// Settings for scripts/build_css.py, which turns the Tailwind classes used on
// the site into static/css/site.css.

// Colours come from CSS variables, so a theme can change them without a build.
const shades = [50, 100, 200, 300, 400, 500, 600, 700, 800, 900];
const palette = (name) => Object.fromEntries(
  shades.map((shade) => [shade, `rgb(var(--color-${name}-${shade}) / <alpha-value>)`]),
);

// The "prose" class styles formatted text people have written, such as bios,
// event descriptions, and CMS pages. It uses the theme's colours too.
const colour = (name, shade) => `rgb(var(--color-${name}-${shade}))`;
const prose = {
  '--tw-prose-body': colour('ink', 800),
  '--tw-prose-headings': colour('ink', 800),
  '--tw-prose-lead': colour('ink', 600),
  '--tw-prose-links': colour('brand', 700),
  '--tw-prose-bold': colour('ink', 800),
  '--tw-prose-counters': colour('ink', 500),
  '--tw-prose-bullets': colour('ink', 400),
  '--tw-prose-hr': colour('ink', 200),
  '--tw-prose-quotes': colour('ink', 700),
  '--tw-prose-quote-borders': colour('brand', 300),
  '--tw-prose-captions': colour('ink', 500),
  // On a dark background, with prose-invert.
  '--tw-prose-invert-body': colour('ink', 100),
  '--tw-prose-invert-links': colour('brand', 300),
  '--tw-prose-invert-bullets': colour('ink', 300),
  '--tw-prose-invert-counters': colour('ink', 300),
};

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
      typography: { DEFAULT: { css: prose } },
    },
  },
  // Both are included in the program. "forms" gives fields a border and padding.
  plugins: [require('@tailwindcss/typography'), require('@tailwindcss/forms')],
};
