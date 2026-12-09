"""
assets_cli - build js/css bundles ahead of the first page request, see #760
"""

# standard
import os
from tempfile import mkstemp
from time import monotonic

# pypi
from flask import current_app
from flask.cli import with_appcontext
from click import command, option
from webassets.bundle import wrap

# homegrown
from scripts import catch_errors
from members.assets import asset_bundles


def bundle_builds():
    """
    list the bundles that write output files, one per file

    A registered bundle with no output of its own (e.g. frontend_js) is a container:
    webassets builds each of its child bundles to the child's output. Children shared
    between containers (frontend_common_js) are listed once.

    :rtype: [(outpath, bundle, extra_filters, ctx), ...]
    """
    builds = {}
    for bundle in asset_bundles.values():
        for leaf, extra_filters, ctx in bundle.iterbuild(wrap(bundle.env, bundle)):
            outpath = leaf.resolve_output(ctx)
            builds.setdefault(outpath, (outpath, leaf, extra_filters, ctx))
    return list(builds.values())


def build_bundle(bundle, extra_filters, ctx, outpath):
    """
    build one bundle to a temporary file in the output directory, then rename it
    over the output file

    webassets' own build truncates the output file and writes it in place, so a
    page request that looks at the file during that write would see it partly
    written. os.replace() swaps in the complete file in one step. A request that
    builds the same bundle at the same time writes the same content, so whichever
    write lands last leaves a complete file.

    :param bundle: webassets Bundle with an output, from bundle_builds()
    :param extra_filters: filters passed down from a container bundle
    :param ctx: webassets build context for bundle
    :param outpath: absolute path of the output file
    """
    outdir = os.path.dirname(outpath)
    os.makedirs(outdir, exist_ok=True)

    fd, tmppath = mkstemp(dir=outdir, prefix='.' + os.path.basename(outpath) + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            # Bundle.build() would lose a container's extra_filters, so this calls
            # _build() with what iterbuild() gave, as Bundle.build() itself does
            bundle._build(ctx, extra_filters, force=True, output=f)
        # mkstemp creates the file mode 600; match what open() would have made
        umask = os.umask(0)
        os.umask(umask)
        os.chmod(tmppath, 0o666 & ~umask)
        os.replace(tmppath, outpath)
    except BaseException:
        if os.path.exists(tmppath):
            os.remove(tmppath)
        raise

    # record the bundle definition, as webassets does after its own build
    if ctx.updater:
        ctx.updater.build_done(bundle, ctx)


@command('build-assets')
@option('--ignore-debug', is_flag=True,
        help='build even when ASSETS_DEBUG is set (pages then use the source files, not the bundles)')
@with_appcontext
@catch_errors
def build_assets(ignore_debug):
    """Build the js/css bundles so the first page request doesn't have to"""
    env = current_app.jinja_env.assets_environment
    if env.debug and not ignore_debug:
        current_app.logger.info('build-assets: ASSETS_DEBUG is set, pages use source files, skipping bundle build')
        return

    builds = bundle_builds()
    current_app.logger.info(f'build-assets: building {len(builds)} bundles')
    start = monotonic()
    failed = []
    for outpath, bundle, extra_filters, ctx in builds:
        bundlestart = monotonic()
        try:
            build_bundle(bundle, extra_filters, ctx, outpath)
            current_app.logger.info(f'build-assets: built {bundle.output} in {monotonic() - bundlestart:.1f}s')
        except Exception as exc:
            # keep going: the other bundles are still useful, and a bundle that fails
            # here is built on its first page request as before
            current_app.logger.error(f'build-assets: {bundle.output} failed: {exc!r}')
            failed.append(bundle.output)

    if failed:
        raise RuntimeError(f'build-assets: {len(failed)} of {len(builds)} bundles failed: {", ".join(failed)}')
    current_app.logger.info(f'build-assets: done in {monotonic() - start:.1f}s')
