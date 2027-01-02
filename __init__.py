"""Repo-root plugin entry file: the SDK declarations from the plugin's own copy of the package,
imported relatively so an installed copy cannot stand in for it."""

from hermes_sdk import Plugin

from .hermes_agent_mixer.hermes.plugin import declare

plugin = Plugin()
declare(plugin)
