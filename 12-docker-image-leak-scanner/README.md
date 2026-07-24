# Docker Image Leak Scanner

Ships a public demo of a proprietary AI product without leaking the
pipeline IP: the demo image is built from a sanitized context where the
proprietary package is physically absent from every layer (replaced by
an inert stub). This script proves it by `docker save`-ing the image
and scanning every layer blob for marker strings. Avoids the classic
"rm in a later layer" trap. Marker list genericized here.
