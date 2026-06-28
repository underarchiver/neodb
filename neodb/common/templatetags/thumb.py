from django import template
from easy_thumbnails.templatetags.thumbnail import thumbnail_url

register = template.Library()


@register.filter
def thumb(source, alias):
    """
    This filter modifies that from `easy_thumbnails` so that
    it can neglect .svg file.
    """
    try:
        if source.url.endswith(".svg"):
            return source.url
        else:
            r = thumbnail_url(source, alias)
            # return thumb URL that easy_thumbnails would produce
            # even if base image isn't stored in neodb-media locally
            # (for URL rewriting/hotlinking to neodb.social)
            if not r:
                return source.url + ".200x200_q85_autocrop_crop-scale.jpg"
            return r
    except Exception:
        return source.url
