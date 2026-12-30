# **maintenance tools**

Tools for organizing the wallpaper library.

## **Setup**

### **Nix**

Enter the development shell from the repository root:

```bash
nix develop
```

### **Non-Nix**

Install dependencies via Poetry:

```bash
poetry install
```

## **Usage**

### **Sorting**

Run these from `scripts/`. Add `--dry-run` to any of them to preview the result.
Existing files are never overwritten.

```bash
# Copy new images from a folder into walled_tiers/<tier>/<category>/
poetry run python resolution_sort.py import --source ~/Downloads/walls

# Move existing images to the right tier after editing TIERS
poetry run python resolution_sort.py resort

# Group existing images by their best base16 theme
poetry run python resolution_sort.py themes -s nord -s gruvbox-dark-hard
```

`themes` builds `walled_themes/<theme>/<tier>/<category>/` out of relative
symlinks, so `walled_tiers/` is unchanged and no images are duplicated. Running it
again rebuilds the links. Without `-s` it chooses from every scheme. Images scoring
below `--min-score` (default 70) go in `unmatched`.

### **Theme matching**

theme_match.py rates how closely wallpapers conform to base16 schemes from
[tinted-theming](https://github.com/tinted-theming/schemes), which are downloaded
once and cached in `~/.cache/walls`.

```bash
# Best schemes for a wallpaper
poetry run python theme_match.py ../walled_tiers/4k/mountain/image.jpg

# Best wallpapers for a scheme (a name or a base16 YAML file)
poetry run python theme_match.py ../walled_tiers/4k -s nord -n 20
```

Scores run from 0 to 100, based on the average perceptual distance between the
image and the nearest palette colours. "Accents" counts how many of base08 to
base0F appear in the image. Without `-s`, clearly dark images are only
compared with dark schemes and clearly light images with light ones; override this
with `--variant`.

## **Logic**

Tiers are determined by horizontal pixel count. Original category names (the
parent folder of the image) are preserved within each resolution tier.
