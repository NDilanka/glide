# Create a bar chart in Calc

In the reviewed workflows panel, enter `Create a bar chart of Pens 7 and Ink 2` and choose **Plan**. Check the labels and values, then choose **Run approved plan**. Open `chart.xlsx` from the results to inspect the editable chart and its source cells on the Items sheet.

Supply up to 12 distinct labels and whole numbers. Use commas or `and` between rows. Quote labels that contain `and` or a standalone number, as in `Make a bar chart with “Paper and Ink” 4, “Box 2” -1, and Pens 7`.

Glide uses local LibreOffice Calc on Linux and in the default WSL distribution on Windows. It creates a fresh workbook with one native horizontal bar series and checks the exported chart's ranges, labels and values against the approved rows before saving. The workflow uses supplied values and creates a new file in the panel's output folder.
