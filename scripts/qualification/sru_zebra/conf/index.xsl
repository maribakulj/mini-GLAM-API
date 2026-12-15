<?xml version="1.0" encoding="UTF-8"?>
<!-- What Zebra indexes of a MARCXML record: its 001 (exact), its title
     and every word of it (the non-approved 590 included, as an index
     serves it). -->
<xsl:stylesheet version="1.0"
    xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
    xmlns:marc="http://www.loc.gov/MARC21/slim"
    xmlns:z="http://indexdata.com/zebra-2.0">
  <xsl:output method="xml" encoding="UTF-8"/>
  <xsl:template match="/marc:record">
    <z:record z:id="{marc:controlfield[@tag='001']}" z:type="update">
      <z:index name="rec:0">
        <xsl:value-of select="marc:controlfield[@tag='001']"/>
      </z:index>
      <xsl:for-each select="marc:datafield[@tag='245']/marc:subfield[@code='a']">
        <z:index name="title:w"><xsl:value-of select="."/></z:index>
      </xsl:for-each>
      <xsl:for-each select="marc:datafield/marc:subfield">
        <z:index name="any:w"><xsl:value-of select="."/></z:index>
      </xsl:for-each>
    </z:record>
  </xsl:template>
</xsl:stylesheet>
