Release notes build-release-0.18.1-orig
=======================================

Released 2026-03-26

Changes
~~~~~~~

-  Bump version: 0.18.0-rc2 → 0.18.0-rc3
   `309b504 <https://github.com/omegaml/omegaml/commit/309b504>`__
-  release build 0.18
   `6b23481 <https://github.com/omegaml/omegaml/commit/6b23481>`__

Bug Fixes
~~~~~~~~~

-  fix: localize the authentication env to avoid cyclic imports
   `be98997 <https://github.com/omegaml/omegaml/commit/be98997>`__
-  fix: ensure loading order of transformers/pytorch prepends tensorflow
   `b11d20e <https://github.com/omegaml/omegaml/commit/b11d20e>`__
-  fix: oras registry fails to provide repo list
   `24e8551 <https://github.com/omegaml/omegaml/commit/24e8551>`__
-  fix: saving transformer models to a repository fails
   `a278081 <https://github.com/omegaml/omegaml/commit/a278081>`__
-  fix: generic model serializer fails for models that serialize to a
   directory
   `e721a42 <https://github.com/omegaml/omegaml/commit/e721a42>`__

Features
~~~~~~~~

-  feat: cli runtime api outputs curl command template
   [48c574a][48c574a](https://github.com/omegaml/omegaml/commit/48c574a)
-  feat: add indexes specification to datasets
   [4f5cb73][4f5cb73](https://github.com/omegaml/omegaml/commit/4f5cb73)

Chores
~~~~~~

-  chore: delay new package upgrades
   `f42cde4 <https://github.com/omegaml/omegaml/commit/f42cde4>`__
-  chore: catch nbconvert exceptions
   `b528943 <https://github.com/omegaml/omegaml/commit/b528943>`__
