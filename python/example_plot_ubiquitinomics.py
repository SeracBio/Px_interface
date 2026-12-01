import os
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from sqlalchemy import create_engine, text


# --- Database credentials ---
pguser = "seracbio"
pgpassword = "H7ETt-hs72uFEURaWR!yuCsjRHVi3uV8rd7f4XipBq"
pghost = "px-seracbio-prod.cfyi0icu0fkt.eu-north-1.rds.amazonaws.com"
pgport = 5432
pgdbname = "postgres"


def connection_mgdb():
    return create_engine(
        f"postgresql+psycopg2://{pguser}:{pgpassword}@{pghost}:{pgport}/{pgdbname}"
    )


engine = connection_mgdb()

query1 = text("""
    SELECT DISTINCT genes, pg, genes_ptm, logfc, uniquecontrast, significant, se_coeff
    FROM px_ubiquitinomics
    WHERE uniquecontrast IN (:contrast)
""")
with engine.connect() as conn:
    gdata01 = pd.read_sql(query1, conn,
                          params={"contrast": "SRB_0011899_DMSO_batch5_set3_October_2026"})

gdata01["logfc"] = pd.to_numeric(gdata01["logfc"], errors="coerce")
gdata01["se_coeff"] = pd.to_numeric(gdata01["se_coeff"], errors="coerce")
gdata01["significant"] = gdata01["significant"].astype(str).str.lower()

print(gdata01.columns.tolist())
print(gdata01["significant"].unique())

mask = (gdata01["significant"] == "true") & (gdata01["logfc"] >= 0)
gdata01["genelabels"] = np.where(mask, gdata01["genes_ptm"], "")
gdata01["signcolor"] = np.where(mask, "1", "0")

# Plot
titlegg1 = "SRB_0011899 DMSO batch5 set3"  # define your title here
y = np.log10(gdata01["se_coeff"])

fig, ax = plt.subplots(figsize=(7, 7))
for level, color in [("0", "#dddddd"), ("1", "#0000ff")]:
    sub = gdata01["signcolor"] == level
    ax.scatter(gdata01.loc[sub, "logfc"], y[sub], c=color, s=12, label=level)

for _, row in gdata01[mask].iterrows():
    ax.text(row["logfc"], np.log10(row["se_coeff"]), row["genelabels"],
            color="black", fontsize=8, ha="center", va="center")

ax.set_xlabel("log2(foldchange)")
ax.set_ylabel("log10(Standard Error)")
ax.set_title(titlegg1)
ax.set_box_aspect(1)
ax.grid(True, color="#ebebeb")
ax.legend(title="signcolor", loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=2, frameon=False)
plt.tight_layout()
plt.show()