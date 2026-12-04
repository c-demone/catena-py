# SPDX-FileCopyrightText: 2022-2026 Chris Demone
# SPDX-License-Identifier: Apache-2.0
# No SDK: read the input with arrow and write Parquet into $LUX_OUT_FIT.
# catena's job driver seals the output (writes _lux.json) after this exits.
library(arrow)

rates <- as.data.frame(open_dataset(Sys.getenv("LUX_IN_RATES")))
fit <- lm(rate ~ day, data = rates)

out <- Sys.getenv("LUX_OUT_FIT")
dir.create(out, recursive = TRUE, showWarnings = FALSE)
write_parquet(data.frame(term = names(coef(fit)), estimate = unname(coef(fit))),
              file.path(out, "coefficients.parquet"))
